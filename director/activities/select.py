"""Picking what the header shows: the enabled, usable, active entries in list order. The first is the island;
the rest are candidates for the compact beside it."""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from director.activities.model import Activity
from director.activities.probe import Invalid, probe
from director.ha import EntityData

_LOGGER = logging.getLogger(__name__)
UNUSABLE_STATES = frozenset({"unavailable", "unknown"})


class EntityView(Protocol):
    def entity(self, entity_id: str) -> EntityData | None: ...


@dataclass(frozen=True)
class Reason:
    """Why an enabled activity can't show, as something worth logging (an ordinary "not active now" has none)."""

    activity_id: str
    text: str


@dataclass(frozen=True)
class Entry:
    """An active activity and the entity it shows."""

    activity: Activity
    entity: EntityData


@dataclass(frozen=True)
class Selected:
    activity: Activity
    entity: EntityData
    skipped: tuple[Reason, ...] = ()  # entries anywhere in the list that couldn't show
    rest: tuple[Entry, ...] = ()  # the later active entries, in list order


@dataclass(frozen=True)
class Inactive:
    reasons: tuple[Reason, ...] = ()


def _unusable(entity_id: str, data: EntityData | None) -> str | None:
    if data is None:
        return f"{entity_id} is not available"
    if data.state in UNUSABLE_STATES:
        return f"{entity_id} is {data.state}"
    return None


def _evaluate(activity: Activity, ha: EntityView, now: datetime) -> EntityData | Reason | None:
    """The activity's entity when it should show, a Reason when its data is unusable, None when it isn't active."""
    entity = ha.entity(activity.entity)
    if (text := _unusable(activity.entity, entity)) is not None:
        return Reason(activity.id, text)
    verdict = probe(activity, entity, now)
    if isinstance(verdict, Invalid):
        return Reason(activity.id, verdict.reason)
    if not verdict.drawable:
        return None  # nothing to draw: a custom condition holding doesn't change that
    condition = activity.active_when
    if condition is None:
        return entity if verdict.active else None
    watched = ha.entity(condition.entity_id)
    if (text := _unusable(condition.entity_id, watched)) is not None:
        return Reason(activity.id, text)
    return entity if condition.match.matches(watched.state) else None


def select(activities: Sequence[Activity], ha: EntityView, now: datetime) -> Selected | Inactive:
    """Every enabled activity that is active and has usable data, the first as the selection and the others as its
    `rest`. A disabled entry is skipped silently; an entry whose data is unusable is skipped with a reason."""
    found = [(a, _evaluate(a, ha, now)) for a in activities if a.enabled]
    skipped = tuple(f for _, f in found if isinstance(f, Reason))
    active = [Entry(a, f) for a, f in found if isinstance(f, EntityData)]
    if not active:
        return Inactive(skipped)
    return Selected(active[0].activity, active[0].entity, skipped, tuple(active[1:]))


class ReasonLog:
    """Logs why an activity can't show once each time that reason changes, not on every state update."""

    def __init__(self, logger: logging.Logger = _LOGGER, lock: AbstractContextManager[object] | None = None) -> None:
        self._lock = threading.Lock() if lock is None else lock
        self._logger = logger
        self._seen: dict[str, str] = {}

    def observe(self, result: Selected | Inactive) -> None:
        reasons: Iterable[Reason] = result.skipped if isinstance(result, Selected) else result.reasons
        current = {r.activity_id: r.text for r in reasons}
        with self._lock:  # observed from render threads and the loop: each change logs once
            for activity_id, text in current.items():
                if self._seen.get(activity_id) != text:
                    self._logger.info("activity %s is not shown: %s", activity_id, text)
            self._seen = current
