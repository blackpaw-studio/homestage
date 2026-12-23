"""The alert island's rotation: which of an activity's alerts is on show.

The alerts take turns in `ordered` order, each for the same dwell, by `activities/rotation.py`'s rules. Each has a
token, its identity when it arrived, so that a poll that only reorders or reissues them changes nothing; an alert
whose end, onset or severity is updated keeps its token, and with it its turn (`_tokens`). One exception to the
order: an alert not on show that is more severe than every alert already in the rotation is shown at once.

`turn` is pure; `AlertRotation` holds one state per activity, shared by a board's feeds, so every feed shows the
same alert.
"""

from __future__ import annotations

import threading
from collections import Counter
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
    token: str | None = None  # the shown alert's, from a rotation; None without one

    @property
    def shown(self) -> Alert:
        return self.alerts[self.at]

    @property
    def key(self) -> str:
        """Which alert is on show: a change of it is a new turn, an update of the same alert is not."""
        return identity(self.shown) if self.token is None else self.token


@dataclass(frozen=True)
class AlertState:
    rotation: RotationState
    members: tuple[Alert, ...]  # the alerts at the last look, in their order
    tokens: tuple[str, ...]  # and each one's token, which the rotation goes by

    @property
    def turn(self) -> AlertTurn:
        return AlertTurn(self.members, self.tokens.index(self.rotation.compact), self.rotation.compact)


def _outranks_all(newcomer: Alert, members: Sequence[Alert]) -> bool:
    rank = SEVERITY_ORDER.index
    return all(rank(newcomer.severity) < rank(m.severity) for m in members)


def _successors(state: AlertState, members: Sequence[Alert]) -> dict[str, str]:
    """Which of `members` are updates of alerts that have gone: new identity to the old one's token. An update is the
    one new alert of an event of which exactly one has gone; with more of either there is no telling."""
    before, now = tuple(map(identity, state.members)), tuple(map(identity, members))
    gone = [(a.event, token) for a, i, token in zip(state.members, before, state.tokens) if i not in now]
    new = [(a.event, i) for a, i in zip(members, now) if i not in before]
    once_gone, once_new = (Counter(event for event, _ in pairs) for pairs in (gone, new))
    heirs = dict(new)
    return {heirs[event]: token for event, token in gone if once_gone[event] == 1 and once_new[event] == 1}


def _tokens(state: AlertState | None, members: Sequence[Alert]) -> tuple[str, ...]:
    """A token for each of `members`: the one it (or the alert it updates) had, else its identity, told apart from
    a token already in use."""
    ids = tuple(map(identity, members))
    if state is None:
        return ids
    known = {**dict(zip(map(identity, state.members), state.tokens)), **_successors(state, members)}
    taken = {known[i] for i in ids if i in known}
    tokens = []
    for i in ids:
        token = known.get(i)
        if token is None:
            token = i
            while token in taken:  # the original of an alert whose update is still here
                token += "+"
            taken.add(token)
        tokens.append(token)
    return tuple(tokens)


def turn(state: AlertState | None, alerts: Sequence[Alert], now: float, interval: float) -> AlertState:
    """The rotation at `now` over `alerts` (at least one). `state` is None for a rotation that starts here."""
    members = ordered(alerts)
    tokens = _tokens(state, members)
    if state is None:
        return AlertState(advance(RotationState(None, now), tokens, tokens, now, interval), members, tokens)
    if tokens[0] != state.rotation.compact and _outranks_all(members[0], state.members):
        return AlertState(RotationState(tokens[0], now, len(tokens) > 1), members, tokens)
    # The previous order, so that an alert that has ended is followed by the one that came after it.
    return AlertState(advance(state.rotation, tokens, state.tokens, now, interval), members, tokens)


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
            return due(state.rotation, state.tokens, self._now(wall), self._interval_s())

    def keep(self, active_ids: Collection[str]) -> None:
        """Forget every activity not among `active_ids`: it starts from its top alert when it returns."""
        with self._lock:
            self._states = {k: v for k, v in self._states.items() if k in active_ids}
