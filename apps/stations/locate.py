"""Works out where a station is from its address, using public lists of towns and motorway exits.

The price list has no coordinates, only addresses like "I-55, EXIT 178" with a town and a state. Two steps:

1. Find the town. A real city wins over a hamlet or a township of the same name in the same state.
2. If the address names an exit, find that exit near the town. Exit numbers repeat, so the highway must agree too.

A station with no matching exit is placed at its town's centre and marked as such. Nothing here uses the network.
"""

import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from enum import IntEnum

EARTH_RADIUS_MILES = 3958.8

# An exit further than this from the town belongs to a different town.
MAX_EXIT_MILES = 15.0
# Without a highway to compare, only an exit this close is believable.
MAX_UNCONFIRMED_EXIT_MILES = 5.0
# Same-named towns closer together than this are the same town in two lists.
SAME_TOWN_MILES = 10.0

type Point = tuple[float, float]


class Source(IntEnum):
    """Lists of towns, most trustworthy first."""

    CHECKED_BY_HAND = 0
    CENSUS_CITY = 1
    CENSUS_UNINCORPORATED = 2
    USGS_PLACE = 3
    CENSUS_TOWNSHIP = 4


@dataclass(frozen=True, slots=True)
class Exit:
    number: str
    highways: frozenset[str]
    point: Point


@dataclass(frozen=True, slots=True)
class Address:
    highways: frozenset[str]
    exits: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Location:
    point: Point | None
    precision: str  # "exit", "town", "ambiguous" or "missing"
    matched: str = ""


def miles_between(a: Point, b: Point) -> float:
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    half_dlat, half_dlon = (lat2 - lat1) / 2, math.radians(b[1] - a[1]) / 2
    h = math.sin(half_dlat) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(half_dlon) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(h))


_ABBREVIATIONS = {
    "st": "saint", "ste": "sainte", "ft": "fort", "mt": "mount", "mtn": "mountain", "n": "north", "s": "south",
    "e": "east", "w": "west", "spgs": "springs", "jct": "junction", "hts": "heights", "pt": "point",
    "twp": "township", "ctr": "center", "centre": "center",
}  # fmt: skip


def town_key(name: str) -> str:
    """'St. Mary's', 'SAINT MARYS' and 'Mc Calla' / 'McCalla' must each compare equal."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()  # Cañon City
    text = re.sub(r"[.'`]", "", plain.lower())
    words = re.sub(r"[^a-z0-9]+", " ", text).split()
    return "".join(_ABBREVIATIONS.get(word, word) for word in words)


_INTERSTATE = re.compile(r"\b(?:I|IH)\s*[-=]?\s*(\d{1,3})\b")
_US_ROUTE = re.compile(r"\bUS\s*-?\s*(?:HWY\s*)?(\d{1,3})\b")
_OTHER_ROUTE = re.compile(r"\b(?:SR|ST|RT|RTE|ROUTE|HWY|[A-Z]{2})\s*-?\s*(\d{1,4})\b")
_ALSO_INTERSTATE = re.compile(r"\bI\s*-?\s*\d{1,3}\s*[/&]\s*(\d{1,3})\b")
_EXIT = re.compile(r"\bEXITS?[\s,#-]*(?:MM\s*)?([A-Z]-?)?(\d{1,3})(?:\s?-?\s?([A-Z])\b)?(?:/(\d{1,3})\b)?")


def highway_keys(text: str) -> frozenset[str]:
    """'I-90 & 94', 'I 90;I 94' and 'IL 47' in one form: I-90, I-94, SR-47."""
    text = text.upper()
    keys = {f"I-{int(n)}" for n in _INTERSTATE.findall(text) + _ALSO_INTERSTATE.findall(text)}
    keys |= {f"US-{int(n)}" for n in _US_ROUTE.findall(text)}
    keys |= {
        f"SR-{int(m[1])}"
        for m in _OTHER_ROUTE.finditer(text)
        if not m[0].startswith(("US", "IH"))  # already counted above
    }
    return frozenset(keys)


def exit_key(number: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", number.upper())


def parse_address(address: str) -> Address:
    text = address.upper()
    exits: list[str] = []
    for prefix, number, letter, second in _EXIT.findall(text):
        exits.append(exit_key(f"{prefix}{int(number)}{letter}"))
        if second:
            exits.append(str(int(second)))
    return Address(highway_keys(_EXIT.sub(" ", text)), tuple(dict.fromkeys(exits)))


@dataclass(frozen=True, slots=True, order=True)
class Town:
    source: Source
    point: Point
    name: str
    state: str


class Gazetteer:
    """Towns by name and state. One name can have several towns."""

    def __init__(self) -> None:
        self._towns: dict[tuple[str, str], list[Town]] = defaultdict(list)

    def add(self, name: str, state: str, point: Point, source: Source) -> None:
        self._towns[town_key(name), state].append(Town(source, point, name, state))

    def find(self, name: str, state: str) -> list[Town]:
        """Every distinct town with this name, best source first."""
        return _distinct(self._towns.get((town_key(name), state), []))

    def is_ambiguous(self, name: str, state: str) -> bool:
        """True if the best list that knows this name has several distinct towns by it."""
        return len(_best_listed(self.find(name, state))) > 1

    def places(self) -> Iterator[Town]:
        """Towns to offer as the start or finish of a trip.

        Same-named cities are all kept, so the API can ask which one is meant. USGS lists thousands of hamlets that
        share a name; those are left out, because asking about them helps nobody.
        """
        for listed in self._towns.values():
            best = _best_listed(_distinct(listed))
            if len(best) == 1 or best[0].source < Source.USGS_PLACE:
                yield from best


def _distinct(towns: Iterable[Town]) -> list[Town]:
    result: list[Town] = []
    for town in sorted(towns):
        if all(miles_between(town.point, other.point) > SAME_TOWN_MILES for other in result):
            result.append(town)
    return result


def _best_listed(towns: Sequence[Town]) -> list[Town]:
    return [town for town in towns if town.source == towns[0].source]


class ExitMap:
    """Exits by number, with and without the letter: '144-B' may be mapped as '144', and the reverse."""

    def __init__(self, exits: Iterable[Exit]) -> None:
        self._exact: dict[str, list[Exit]] = defaultdict(list)
        self._number: dict[str, list[Exit]] = defaultdict(list)
        for item in exits:
            for part in re.split(r"[;,/]", item.number):
                if key := exit_key(part):
                    self._exact[key].append(item)
                    self._number[re.sub(r"(?<=\d)[A-Z]+$", "", key)].append(item)

    def candidates(self, number: str) -> list[Exit]:
        return self._exact.get(number, []) + self._number.get(re.sub(r"(?<=\d)[A-Z]+$", "", number), [])


def _nearest_exit(address: Address, towns: Sequence[Town], exits: ExitMap) -> tuple[Exit, str] | None:
    best: tuple[float, Exit, str] | None = None
    for number in address.exits:
        for item in exits.candidates(number):
            if address.highways and item.highways:
                if not address.highways & item.highways:
                    continue
                # The highway and the number agree, so this also tells which of several same-named towns is meant.
                distance = min(miles_between(town.point, item.point) for town in towns)
                limit = MAX_EXIT_MILES
            else:
                distance = miles_between(towns[0].point, item.point)
                limit = MAX_UNCONFIRMED_EXIT_MILES
            if distance <= limit and (best is None or distance < best[0]):
                best = (distance, item, number)
    return None if best is None else (best[1], best[2])


def locate(address: str, city: str, state: str, towns: Gazetteer, exits: ExitMap) -> Location:
    found_towns = towns.find(city, state)
    if not found_towns:
        return Location(None, "missing")
    parsed = parse_address(address)
    if found := _nearest_exit(parsed, found_towns, exits):
        item, number = found
        shared = sorted(parsed.highways & item.highways)
        return Location(item.point, "exit", f"{shared[0] if shared else 'unconfirmed highway'} exit {number}")
    # Several towns share the name and nothing says which one is meant. The best-listed one is a guess.
    precision = "ambiguous" if towns.is_ambiguous(city, state) else "town"
    return Location(found_towns[0].point, precision, f"{city}, {state}")
