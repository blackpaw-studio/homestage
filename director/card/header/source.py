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


class ClockHeader:
    """The clock alone, centred: there are no activities yet."""

    def __init__(self, tz: tzinfo) -> None:
        self._tz = tz

    def pose(self, now: datetime, content: Any) -> HeaderPose:
        if isinstance(content, NpIdle):
            return HeaderPose(None)  # the idle face is the clock, at 322 px
        return HeaderPose(clock_pose(clock_slot(now, self._tz), docked=False))
