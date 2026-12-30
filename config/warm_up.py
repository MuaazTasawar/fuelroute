"""Loads everything a request needs before the first one arrives."""

import logging

import numpy as np
from django.db import DatabaseError, InterfaceError, connection

from apps.places import gazetteer
from apps.planner.plan import Vehicle, make_plan
from apps.planner.simplify import simplify
from apps.routing.base import Route
from apps.stations.index import get_index

logger = logging.getLogger(__name__)


def warm_up() -> None:
    gazetteer.warm_up()
    try:
        index = get_index()
        if len(index):
            # NumPy is slow the first time each of its functions runs. A short trip in Nebraska runs them all.
            route = Route(208.0, 12000.0, "_yfyF~fjaR?_ibE?_ibE?_ibE?_ibE", "warm-up")
            make_plan(route, index, Vehicle(start_fuel=1.0))
            simplify(np.linspace((41.0, -100.0), (41.0, -96.0), 50))
    except (DatabaseError, InterfaceError) as exc:
        logger.warning("The stations will be loaded by the first request instead: %s", type(exc).__name__)
    finally:
        # The server copies this process to make its workers, and two processes must not share a connection.
        connection.close()
