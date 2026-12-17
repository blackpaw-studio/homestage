"""The delivery card's phase and countdown. Pure.

The phase comes from the order status, mapped through the card's `status_phases`, plus the
courier's distance to home. A status mapped to a phase sets at least that phase. Once the
courier has the order (the status maps past Picking up, or is unmapped and a courier is
tracked), distance promotes it: within NEARBY_M is Nearby, within DOOR_M is At the door. A
status mapped to Preparing or Picking up is never promoted by distance: the courier may be at
a restaurant near home, and their GPS is live while collecting the order. A phase reached by distance is left only past HYSTERESIS × its
threshold, so GPS jitter on the boundary doesn't flap it. When the status and the tracker both
drop out at once (unknown or unavailable), the last phase holds.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime

from director.card.geo import LatLon, haversine_m
from director.rules import Phase

DOOR_M = 150.0
NEARBY_M = 1000.0
HYSTERESIS = 1.3
PHASES: tuple[Phase, ...] = ("preparing", "picking_up", "on_the_way", "nearby", "at_door")


BY_STATUS_ONLY: frozenset[Phase] = frozenset({"preparing", "picking_up"})  # distance never promotes these


def rank(phase: Phase) -> int:
    return PHASES.index(phase)


def phase_for(status: str | None, status_phases: Mapping[str, Phase], courier: LatLon | None,
              home: LatLon | None, previous: Phase | None) -> Phase:
    """`previous` is the phase last shown (None when there is no history, as in replay)."""
    if status is None and courier is None and previous is not None:
        return previous  # both inputs dropped out at once (a reload or poll error): hold, don't regress
    mapped = status_phases.get(status) if status is not None else None
    base: Phase = mapped or ("on_the_way" if courier is not None else "preparing")
    if base in BY_STATUS_ONLY or courier is None or home is None:
        return base
    return max(base, _by_distance(haversine_m(courier, home), previous), key=rank)


def _by_distance(metres: float, previous: Phase | None) -> Phase:
    held = rank(previous) if previous is not None else -1
    if metres <= DOOR_M * (HYSTERESIS if held >= rank("at_door") else 1):
        return "at_door"
    if metres <= NEARBY_M * (HYSTERESIS if held >= rank("nearby") else 1):
        return "nearby"
    return "on_the_way"


def countdown_minutes(eta: datetime | None, now: datetime) -> int | None:
    """Whole minutes to the ETA, rounded up; 0 or less once it has passed; None without an ETA."""
    if eta is None:
        return None
    return math.ceil((eta - now).total_seconds() / 60)


def distance_text(metres: float) -> str:
    """"0.9 km": the Nearby status line's distance."""
    return f"{metres / 1000:.1f} km"
