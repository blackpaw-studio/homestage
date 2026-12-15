"""The compact slot's rotation: which of the later active activities sits beside the island.

With two or more candidates the compact advances to the next one every interval and wraps round. When the set of
candidates changes the compact stays if it is still one; otherwise the slot takes the first candidate after its
place in the list. Any change of compact restarts the timer, and so does the set growing from one candidate to more,
so the first rotation always comes a full interval after there is something to rotate to.

`advance` and `due` are pure; `CompactRotation` holds the one state a board's feeds share, so every feed shows the
same compact. `advance` is idempotent for the same inputs, so whichever feed looks first moves it for all. Feeds look from render
threads as well as the loop, so a look is atomic under a lock.
"""

from __future__ import annotations

import math
import threading
from contextlib import AbstractContextManager
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class RotationState:
    """The compact on show (None for none) and since when, on a steady clock. `rotating`: the last look had two or
    more candidates, so the timer is running."""

    compact: str | None
    since: float
    rotating: bool = False


def _after(departed: str, candidates: Sequence[str], order: Sequence[str]) -> str:
    """The first candidate after `departed`'s place in `order`, wrapping round; the first candidate when it has
    left the list."""
    if departed not in order:
        return candidates[0]
    at = order.index(departed)
    rank = {a: (i - at - 1) % len(order) for i, a in enumerate(order)}
    return min(candidates, key=lambda c: rank.get(c, len(order)))


def advance(state: RotationState, candidates: Sequence[str], order: Sequence[str], now: float,
            interval: float) -> RotationState:
    """The rotation at `now`, given the compact candidates (in list order) and the whole list's ids."""
    several = len(candidates) >= 2
    if not candidates:
        return state if state.compact is None else RotationState(None, now)
    if state.compact is None:
        return RotationState(candidates[0], now, several)
    if state.compact not in candidates:
        return RotationState(_after(state.compact, candidates, order), now, several)
    if not several:
        return RotationState(state.compact, state.since)
    if not state.rotating:  # something to rotate to at last: a full interval from now
        return RotationState(state.compact, now, True)
    steps = math.floor((now - state.since) / interval)
    if steps < 1:
        return state
    at = list(candidates).index(state.compact)
    return RotationState(candidates[(at + steps) % len(candidates)], state.since + steps * interval, True)


def due(state: RotationState, candidates: Sequence[str], now: float, interval: float) -> float | None:
    """Seconds until the compact next rotates; None when there is nothing to rotate through."""
    if len(candidates) < 2 or state.compact is None:
        return None
    return max(0.0, state.since + interval - now)


class CompactRotation:
    """The rotation one board's feeds share. `monotonic` times it (None: the frame's wall time, for previews);
    `interval_s` is read on every look, so a settings change applies at once."""

    def __init__(self, monotonic: Callable[[], float] | None, interval_s: Callable[[], float],
                 lock: AbstractContextManager[object] | None = None) -> None:
        self._lock = threading.Lock() if lock is None else lock
        self._monotonic = monotonic
        self._interval_s = interval_s
        self._state = RotationState(None, 0.0)

    def _now(self, wall: datetime) -> float:
        return wall.timestamp() if self._monotonic is None else self._monotonic()

    def pick(self, candidates: Sequence[str], order: Sequence[str], wall: datetime) -> str | None:
        """The compact to show now among `candidates`. Atomic: feeds pick from render threads and the loop."""
        with self._lock:
            self._state = advance(self._state, candidates, order, self._now(wall), self._interval_s())
            return self._state.compact

    def due(self, candidates: Sequence[str], wall: datetime) -> float | None:
        """Seconds until the compact next rotates, from the state the last `pick` left."""
        with self._lock:
            return due(self._state, candidates, self._now(wall), self._interval_s())
