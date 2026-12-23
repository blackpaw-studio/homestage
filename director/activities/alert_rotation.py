"""The alert island's rotation: which of an activity's alerts is on show.

The alerts take turns in `ordered` order, each for the same dwell, by `activities/rotation.py`'s rules, keyed by
their identity so that a poll that only reorders or reissues them changes nothing. One exception: a newcomer more
severe than every alert already in the rotation is shown at once.

`turn` is pure; `AlertRotation` holds one state per activity, shared by a board's feeds, so every feed shows the
same alert.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Collection, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime

from director.activities.alerts import Alert, identity, ordered
from director.activities.model import SEVERITY_ORDER
from director.activities.rotation import RotationState, advance, due


@dataclass(frozen=True)
class AlertTurn:
    """The alerts in their order, and which of them is on show."""

    alerts: tuple[Alert, ...]
    at: int = 0

    @property
    def shown(self) -> Alert:
        return self.alerts[self.at]

    @property
    def key(self) -> str:
        """Which alert is on show: a change of it is a new turn."""
        return identity(self.shown)


@dataclass(frozen=True)
class AlertState:
    rotation: RotationState
    members: tuple[Alert, ...]  # the alerts at the last look, in their order

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(map(identity, self.members))

    @property
    def turn(self) -> AlertTurn:
        return AlertTurn(self.members, self.ids.index(self.rotation.compact))


def _outranks_all(newcomer: Alert, members: Sequence[Alert]) -> bool:
    rank = SEVERITY_ORDER.index
    return all(rank(newcomer.severity) < rank(m.severity) for m in members)


def turn(state: AlertState | None, alerts: Sequence[Alert], now: float, interval: float) -> AlertState:
    """The rotation at `now` over `alerts` (at least one). `state` is None for a rotation that starts here."""
    members = ordered(alerts)
    ids = tuple(map(identity, members))
    if state is None:
        return AlertState(advance(RotationState(None, now), ids, ids, now, interval), members)
    if ids[0] not in state.ids and _outranks_all(members[0], state.members):
        return AlertState(RotationState(ids[0], now, len(ids) > 1), members)
    # The previous order, so that an alert that has ended is followed by the one that came after it.
    return AlertState(advance(state.rotation, ids, state.ids, now, interval), members)


class AlertRotation:
    """The alert rotations one board's feeds share, by activity id. `monotonic` times them (None: the frame's wall
    time, for previews); `interval_s` is read on every look, so a settings change applies at once."""

    def __init__(self, monotonic: Callable[[], float] | None, interval_s: Callable[[], float],
                 lock: AbstractContextManager[object] | None = None) -> None:
        self._lock = threading.Lock() if lock is None else lock
        self._monotonic = monotonic
        self._interval_s = interval_s
        self._states: dict[str, AlertState] = {}

    def _now(self, wall: datetime) -> float:
        return wall.timestamp() if self._monotonic is None else self._monotonic()

    def pick(self, activity_id: str, alerts: Sequence[Alert], wall: datetime) -> AlertTurn | None:
        """The alert to show now for `activity_id`, which has `alerts`; None when there are none. Atomic: feeds
        pick from render threads and the loop."""
        with self._lock:
            if not alerts:
                self._states = {k: v for k, v in self._states.items() if k != activity_id}
                return None
            state = turn(self._states.get(activity_id), alerts, self._now(wall), self._interval_s())
            self._states = {**self._states, activity_id: state}
            return state.turn

    def due(self, activity_id: str, wall: datetime) -> float | None:
        """Seconds until `activity_id` moves to its next alert, from the state the last `pick` left; None when there
        is nothing to move to."""
        with self._lock:
            state = self._states.get(activity_id)
            if state is None:
                return None
            return due(state.rotation, state.ids, self._now(wall), self._interval_s())

    def keep(self, active_ids: Collection[str]) -> None:
        """Forget every activity not among `active_ids`: it starts from its top alert when it returns."""
        with self._lock:
            self._states = {k: v for k, v in self._states.items() if k in active_ids}
