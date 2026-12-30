"""Turns what a person types into a point in the USA.

Towns and coordinates are answered from memory. Only a street address needs an outside service.
"""

import csv
import difflib
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from django.conf import settings

from apps.common.errors import Problem
from apps.stations.locate import town_key
from apps.stations.states import CANADIAN_CODES, US_CODES, US_STATES

from . import census, outline

MAX_LENGTH = 200
FORMATS = 'Use "City, ST", a street address with city and state, or "latitude, longitude".'

_COORDINATES = re.compile(r"\s*([+-]?\d{1,3}(?:\.\d+)?)\s*[,\s]\s*([+-]?\d{1,3}(?:\.\d+)?)\s*")
_COUNTRY = re.compile(r"[,\s]+(?:USA|U\.S\.A\.|US|U\.S\.|United States(?: of America)?)\s*$", re.IGNORECASE)
_ZIP = re.compile(r"[,\s]+\d{5}(?:-\d{4})?\s*$")
_STATE_NAMES = {name.lower(): code for name, code in US_STATES.items()}
# Longest first, so that "West Virginia" is not read as "Virginia".
_ENDS_WITH_STATE = re.compile(
    r"(.*?)[,\s]+(" + "|".join(sorted([*_STATE_NAMES, *(c.lower() for c in US_CODES)], key=len, reverse=True)) + r")",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True, slots=True)
class Place:
    label: str
    latitude: float
    longitude: float
    # Calls made to an outside service to find it: 1 for a street address seen for the first time, otherwise 0.
    outside_calls: int = 0


type Town = tuple[str, float, float]


@lru_cache(maxsize=1)
def _towns() -> dict[str, dict[str, list[Town]]]:
    """State code, then name key, then the towns with that name."""
    towns: dict[str, dict[str, list[Town]]] = defaultdict(dict)
    with (settings.BASE_DIR / "data" / "places.csv").open(encoding="utf-8", newline="") as file:
        rows = csv.reader(file)
        next(rows)
        for name, state, latitude, longitude, key in rows:
            towns[state].setdefault(key, []).append((name, float(latitude), float(longitude)))
    return dict(towns)


def warm_up() -> None:
    """Loads the files before the first request needs them."""
    _towns()
    outline.in_usa(39.8, -98.6)


def resolve(text: str) -> Place:
    text = " ".join(text.split())
    if not text or len(text) > MAX_LENGTH:
        raise Problem(400, "invalid_place", f"A place must have 1 to {MAX_LENGTH} characters. {FORMATS}")
    if match := _COORDINATES.fullmatch(text):
        return from_coordinates(float(match[1]), float(match[2]))

    bare = _ZIP.sub("", _COUNTRY.sub("", text))
    match = _ENDS_WITH_STATE.fullmatch(bare)
    if match is None:
        raise _without_state(text, bare)
    before, state = match[1].strip(" ,"), match[2]
    state = _STATE_NAMES.get(state.lower(), state.upper())
    if not before:
        raise _without_state(text, bare)

    # "Brooklyn, New York, NY": the first part is the most precise one.
    name = before.split(",")[0]
    towns = _towns()[state].get(town_key(name), [])
    if len(towns) > 1:
        # "Lakeview" and "Lake View" share a key but are different towns.
        towns = [town for town in towns if town[0].lower() == name.lower()] or towns
    if len(towns) == 1:
        label, latitude, longitude = towns[0]
        return Place(f"{label}, {state}", latitude, longitude)
    if towns:
        raise Problem(
            400,
            "ambiguous_place",
            f'There are {len(towns)} places called "{towns[0][0]}, {state}". Send the coordinates of the one you mean.',
            {"options": [{"latitude": lat, "longitude": lon} for _, lat, lon in towns]},
        )
    if any(character.isdigit() for character in before):
        return _from_address(text)
    raise _unknown(text, name, state)


def from_coordinates(latitude: float, longitude: float) -> Place:
    label = f"{round(latitude, 5)}, {round(longitude, 5)}"
    if outline.in_usa(latitude, longitude):
        return Place(label, latitude, longitude)
    message = f"{label} is not in the USA."
    if outline.in_usa(longitude, latitude):
        message += " Latitude comes first: did you swap the two?"
    raise Problem(400, "outside_usa", message)


def _from_address(text: str) -> Place:
    found, calls = census.find_address(text)
    if found is None:
        raise Problem(400, "unknown_place", f'The address "{text}" was not found. {FORMATS}')
    if found.state not in US_CODES:
        raise Problem(400, "outside_usa", f"{found.label} is not in one of the 50 states or Washington DC.")
    return Place(found.label, found.latitude, found.longitude, calls)


def _without_state(text: str, bare: str) -> Problem:
    last = bare.rsplit(",", 1)[-1].strip()
    if "," in bare and last.upper() in CANADIAN_CODES:
        return Problem(400, "outside_usa", f'"{text}" is not in the USA.')
    key = town_key(bare)
    if (state := _STATE_NAMES.get(bare.lower())) and key not in _towns()[state]:
        return Problem(400, "unknown_place", f'"{text}" is a whole state. {FORMATS}')
    if state:  # "New York"
        return Problem(400, "state_required", f'Did you mean "{bare}, {state}"?', {"states": [state]})
    states = [state for state, towns in sorted(_towns().items()) if key in towns]
    if not states:
        return Problem(400, "unknown_place", f'"{text}" was not found. {FORMATS}')
    return Problem(
        400,
        "state_required",
        f'Add the state to "{text}", for example "{bare}, {states[0]}".',
        {"states": states},
    )


def _unknown(text: str, name: str, state: str) -> Problem:
    towns = _towns()[state]
    close = difflib.get_close_matches(town_key(name), towns, n=3, cutoff=0.75)
    suggestions = [f"{towns[key][0][0]}, {state}" for key in close]
    message = f'"{text}" was not found. ' + (f"Did you mean {suggestions[0]}?" if suggestions else FORMATS)
    return Problem(400, "unknown_place", message, {"suggestions": suggestions} if suggestions else None)
