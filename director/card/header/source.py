"""Where the header's state comes from."""

from __future__ import annotations

from datetime import datetime, tzinfo
from typing import Any, Protocol

from director.card.header.clock import clock_pose, clock_slot
from director.card.header.paint import HeaderPose
from director.card.np_layout import NpIdle


class HeaderSource(Protocol):
    def pose(self, now: datetime, content: Any) -> HeaderPose:
        """The header for the frame `content` describes (the inner renderer's `RenderResult.content`)."""
        ...

    def with_clock(self, on: bool) -> "HeaderSource":
        """The same source with the clock switched on or off (a source's own `clock` setting)."""
        ...


class ClockHeader:
    """The clock alone, centred: there are no activities yet. `clock=False` leaves the header empty."""

    def __init__(self, tz: tzinfo, clock: bool = True) -> None:
        self._tz = tz
        self._clock = clock

    def with_clock(self, on: bool) -> "ClockHeader":
        return ClockHeader(self._tz, on)

    def pose(self, now: datetime, content: Any) -> HeaderPose:
        if not self._clock or isinstance(content, NpIdle):  # the idle face is the clock, at 322 px
            return HeaderPose(None)
        return HeaderPose(clock_pose(clock_slot(now, self._tz), docked=False))
