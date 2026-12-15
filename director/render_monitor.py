"""How free the event loop is, and how long card renders take.

A probe task sleeps `tick_s` at a time and records how late it woke: that lateness is the loop lag, the time
something else held the loop. Render jobs report their wall time per kind through `record` (always on the loop).
Once a window, one INFO line summarizes both and the window starts afresh. A single lag over `warn_s` logs a
WARNING, at most once every `warn_every_s`.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from typing import Protocol

from director.clock import Clock

_LOGGER = logging.getLogger(__name__)

KINDS = ("card", "delivery", "np", "header_repaint", "preview")
TICK_S = 0.25
WINDOW_S = 300.0
WARN_S = 0.25
WARN_EVERY_S = 60.0


class Logger(Protocol):
    def info(self, msg: str, *args: object) -> None: ...

    def warning(self, msg: str, *args: object) -> None: ...


def _rank(sorted_values: Sequence[float], pct: float) -> float:
    """Nearest-rank percentile of non-empty sorted values."""
    return sorted_values[max(1, math.ceil(pct / 100 * len(sorted_values))) - 1]


def _ms(secs: float) -> str:
    return f"{round(secs * 1000)}ms"


def _lag_part(lags: Sequence[float]) -> str:
    if not lags:
        return "lag n=0"
    ordered = sorted(lags)
    return f"lag p50={_ms(_rank(ordered, 50))} p95={_ms(_rank(ordered, 95))} max={_ms(ordered[-1])} n={len(ordered)}"


def _kind_part(kind: str, secs: Sequence[float]) -> str:
    if not secs:
        return f"{kind} n=0"
    ordered = sorted(secs)
    return f"{kind} n={len(ordered)} p95={_ms(_rank(ordered, 95))} max={_ms(ordered[-1])}"


def summarize(lags: Sequence[float], renders: Mapping[str, Sequence[float]]) -> str:
    """One line: loop lag p50/p95/max, then count/p95/max for each render kind."""
    kinds = [*KINDS, *sorted(k for k in renders if k not in KINDS)]
    return "; ".join([_lag_part(lags), *(_kind_part(k, renders.get(k, ())) for k in kinds)])


class RenderMonitor:
    def __init__(self, clock: Clock, logger: Logger = _LOGGER, tick_s: float = TICK_S, window_s: float = WINDOW_S,
                 warn_s: float = WARN_S, warn_every_s: float = WARN_EVERY_S) -> None:
        self._clock = clock
        self._logger = logger
        self._tick_s = tick_s
        self._window_s = window_s
        self._warn_s = warn_s
        self._warn_every_s = warn_every_s
        self._lags: tuple[float, ...] = ()
        self._renders: dict[str, tuple[float, ...]] = {}

    def record(self, kind: str, secs: float) -> None:
        """A finished render job's wall time. Called on the loop."""
        self._renders = {**self._renders, kind: (*self._renders.get(kind, ()), secs)}

    def summary(self) -> str:
        return summarize(self._lags, self._renders)

    async def run(self) -> None:
        window_start = self._clock.monotonic()
        last_warning: float | None = None
        while True:
            due = self._clock.monotonic() + self._tick_s
            await self._clock.sleep(self._tick_s)
            now = self._clock.monotonic()
            lag = max(0.0, now - due)
            self._lags = (*self._lags, lag)
            if lag > self._warn_s and (last_warning is None or now - last_warning >= self._warn_every_s):
                self._logger.warning("event loop lag %s: something held the loop", _ms(lag))
                last_warning = now
            if now - window_start >= self._window_s:
                self._logger.info("render monitor: %s", self.summary())
                self._lags, self._renders = (), {}
                window_start = now
