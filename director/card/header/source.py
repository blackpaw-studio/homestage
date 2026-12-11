"""Where the header's state comes from."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any, Protocol

from director.activities.board import ActivityBoard
from director.activities.logos import NO_LOGOS, Logos
from director.activities.model import ScoreTemplate
from director.activities.select import Inactive, Selected
from director.card.header.clock import Slot, clock_pose, clock_slot
from director.card.header.island import Geometry, IslandPose
from director.card.header.paint import HeaderPose
from director.card.header.templates import RENDERERS
from director.card.header.tokens import ISLAND_GAP, MARGIN
from director.card.np_layout import NpIdle

_LOGGER = logging.getLogger(__name__)
Remove = Callable[[], None]


class HeaderSource(Protocol):
    def pose(self, now: datetime, content: Any) -> HeaderPose:
        """The header for the frame `content` describes (the inner renderer's `RenderResult.content`)."""
        ...

    def with_clock(self, on: bool) -> "HeaderSource":
        """The same source with the clock switched on or off (a source's own `clock` setting)."""
        ...

    def shown(self, key: object) -> object:
        """Which activity `key` has on show (None for none): a change here starts a transition, so it is never
        held back by the repaint throttle."""
        ...

    def key(self, now: datetime) -> object:
        """What, apart from the time, decides the header's look: equal keys mean an equal header."""
        ...

    def add_listener(self, listener: Callable[[], None]) -> Remove:
        """Call `listener` when the key may have changed (HA state or an edit to the activities)."""
        ...


class ClockHeader:
    """The clock alone, centred: there are no activities yet. `clock=False` leaves the header empty."""

    def __init__(self, tz: tzinfo, clock: bool = True) -> None:
        self._tz = tz
        self._clock = clock

    def with_clock(self, on: bool) -> "ClockHeader":
        return ClockHeader(self._tz, on)

    def key(self, now: datetime) -> object:
        return None

    def shown(self, key: object) -> object:
        return None

    def add_listener(self, listener: Callable[[], None]) -> Remove:
        return lambda: None

    def pose(self, now: datetime, content: Any) -> HeaderPose:
        if not self._clock or isinstance(content, NpIdle):  # the idle face is the clock, at 322 px
            return HeaderPose(None)
        return HeaderPose(clock_pose(clock_slot(now, self._tz), docked=False))


@dataclass(frozen=True)
class HeaderKey:
    """What decides the island's look: the selection, and for a score the logos that have arrived (a logo showing
    up redraws the same selection)."""

    chosen: Selected | Inactive
    logos: int = 0


class ActivityHeader:
    """The clock, and beside it the selected activity's island. With an island the clock docks at the margin and
    the island fills the rest of the row; without a clock the island spans margin to margin."""

    def __init__(self, tz: tzinfo, board: ActivityBoard, clock: bool = True, logos: Logos = NO_LOGOS) -> None:
        self._tz = tz
        self._board = board
        self._clock = clock
        self._logos = logos

    def with_clock(self, on: bool) -> "ActivityHeader":
        return ActivityHeader(self._tz, self._board, on, self._logos)

    def key(self, now: datetime) -> HeaderKey:
        chosen = self._board.select(now, RENDERERS.keys())
        scored = isinstance(chosen, Selected) and isinstance(chosen.activity.template, ScoreTemplate)
        return HeaderKey(chosen, self._logos.version if scored else 0)

    def shown(self, key: object) -> object:
        return key.chosen.activity.id if isinstance(key, HeaderKey) and isinstance(key.chosen, Selected) else None

    def add_listener(self, listener: Callable[[], None]) -> Remove:
        return self._board.add_listener(listener)

    def pose(self, now: datetime, content: Any) -> HeaderPose:
        shown = self._clock and not isinstance(content, NpIdle)  # the idle face is the clock, at 322 px
        slot = clock_slot(now, self._tz)
        island = self._island(now, slot, shown)
        clock = clock_pose(slot, docked=island is not None) if shown else None
        return HeaderPose(clock, island)

    def _island(self, now: datetime, slot: Slot, clock_shown: bool) -> IslandPose | None:
        chosen = self.key(now).chosen
        if not isinstance(chosen, Selected):
            return None
        geo = Geometry(MARGIN + slot.width + ISLAND_GAP if clock_shown else MARGIN)
        try:
            drawn = RENDERERS[chosen.activity.template.type](chosen.activity, chosen.entity, geo, now, self._tz,
                                                                  self._logos)
        except Exception as exc:  # a bad value in one entity must not take the card down with it
            _LOGGER.warning("activity %s could not be drawn: %s", chosen.activity.id, type(exc).__name__)
            return None
        return IslandPose(geo, drawn, key=chosen.activity.id)
