"""Where the header's state comes from."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any, Protocol

from director.activities.board import ActivityBoard
from director.activities.logos import NO_LOGOS, Logos
from director.activities.calendar import countdown_step, next_change_in
from director.activities.model import CalendarTemplate, ScoreTemplate
from director.activities.rotation import CompactRotation
from director.activities.select import Inactive, Selected
from director.card.header.clock import Slot, clock_pose, clock_slot
from director.card.header.island import Geometry, IslandPose
from director.card.header.pair import pick_tier, primary_geometry
from director.card.header.paint import HeaderPose
from director.card.header.templates import RENDERERS, TEMPLATES
from director.card.header.templates.now_playing import next_step_in, progress_step
from director.card.header.tokens import FRAME, ISLAND_GAP, MARGIN
from director.settings import DEFAULT_COMPACT_ROTATE_S
from director.card.np_layout import NpIdle

_LOGGER = logging.getLogger(__name__)
BAR_REPAINT_S = 1.0  # a now playing bar is repainted no more often than this, however short its steps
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

    def next_change(self, now: datetime) -> float | None:
        """Seconds until the key changes with nothing else happening (the compact's next rotation); None for
        never."""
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

    def next_change(self, now: datetime) -> float | None:
        return None

    def pose(self, now: datetime, content: Any) -> HeaderPose:
        if not self._clock or isinstance(content, NpIdle):  # the idle face is the clock, at 322 px
            return HeaderPose(None)
        return HeaderPose(clock_pose(clock_slot(now, self._tz), docked=False))


@dataclass(frozen=True)
class HeaderKey:
    """What decides the islands' look: the selection (without its later entries), the compact beside it if any,
    and when either is a score the logos that have arrived (a logo showing up redraws the same selection)."""

    chosen: Selected | Inactive
    logos: int = 0
    compact: Selected | None = None
    progress: tuple[int | None, ...] = ()  # a now playing bar's fill, quantised: it moves with time alone
    countdown: tuple[int | None, ...] = ()  # a calendar chip's minutes (0 for Now): it counts down with time alone


def _progress(*shown: Selected | None, now: datetime) -> tuple[int | None, ...]:
    """The fill of each now_playing island among `shown`, quantised to the bar's steps (a held item stays put)."""
    return tuple(progress_step(s.entity.attributes, s.entity.state, now) for s in shown
                 if s is not None and s.activity.template.type == "now_playing")


def _bar_due(*shown: Selected | None, now: datetime) -> float | None:
    """Seconds until the soonest now_playing bar among `shown` moves a step, at most once a second."""
    dues = [next_step_in(s.entity.attributes, s.entity.state, now) for s in shown
            if s is not None and s.activity.template.type == "now_playing"]
    return max(BAR_REPAINT_S, min(d for d in dues if d is not None)) if any(d is not None for d in dues) else None


def _countdown(*shown: Selected | None, now: datetime) -> tuple[int | None, ...]:
    """What each calendar island among `shown` reads: minutes to the start, 0 for "Now"."""
    return tuple(countdown_step(s.entity.attributes, now, s.activity.template.lead_min) for s in shown
                 if s is not None and isinstance(s.activity.template, CalendarTemplate))


def _scored(chosen: Selected | None) -> bool:
    return chosen is not None and isinstance(chosen.activity.template, ScoreTemplate)


class ActivityHeader:
    """The clock, and beside it the selected activity's island. With an island the clock docks at the margin and
    the island fills the rest of the row; without a clock the island spans margin to margin. With two or more
    active, the first is the primary island and a compact pill beside it shows one of the others, which the
    shared `rotation` picks. `templates` are the template types this header may draw (default: all of them); an
    activity of another type is never selected, so it falls through to the next one."""

    def __init__(self, tz: tzinfo, board: ActivityBoard, clock: bool = True, logos: Logos = NO_LOGOS,
                 rotation: CompactRotation | None = None, templates: frozenset[str] | None = None) -> None:
        self._tz = tz
        self._templates = frozenset(TEMPLATES) if templates is None else templates
        self._board = board
        self._clock = clock
        self._logos = logos
        self._rotation = rotation or CompactRotation(None, lambda: DEFAULT_COMPACT_ROTATE_S)

    def with_clock(self, on: bool) -> "ActivityHeader":
        return ActivityHeader(self._tz, self._board, on, self._logos, self._rotation, self._templates)

    def key(self, now: datetime) -> HeaderKey:
        chosen = self._board.select(now, self._templates)
        if not isinstance(chosen, Selected):
            return HeaderKey(chosen)
        picked = self._rotation.pick(tuple(e.activity.id for e in chosen.rest), self._board.order(), now)
        entry = next((e for e in chosen.rest if e.activity.id == picked), None)
        compact = None if entry is None else Selected(entry.activity, entry.entity)
        primary = Selected(chosen.activity, chosen.entity, chosen.skipped)
        scored = _scored(primary) or _scored(compact)
        return HeaderKey(primary, self._logos.version if scored else 0, compact, _progress(primary, compact, now=now),
                         _countdown(primary, compact, now=now))

    def shown(self, key: object) -> object:
        if not isinstance(key, HeaderKey) or not isinstance(key.chosen, Selected):
            return None
        primary = key.chosen.activity.id
        return primary if key.compact is None else (primary, key.compact.activity.id)

    def add_listener(self, listener: Callable[[], None]) -> Remove:
        return self._board.add_listener(listener)

    def next_change(self, now: datetime) -> float | None:
        dues = [self._calendar_due(now)]
        chosen = self._board.select(now, self._templates)
        if isinstance(chosen, Selected):
            candidates = tuple(e.activity.id for e in chosen.rest)
            self._rotation.pick(candidates, self._board.order(), now)
            key = self.key(now)
            dues += [self._rotation.due(candidates, now),
                     _bar_due(key.chosen if isinstance(key.chosen, Selected) else None, key.compact, now=now)]
        return min((d for d in dues if d is not None), default=None)

    def _calendar_due(self, now: datetime) -> float | None:
        """Seconds until a calendar chip appears, turns its countdown over or hides: the earliest over every one,
        shown or not (an unshown chip has no event to wake the header for)."""
        if "calendar" not in self._templates:
            return None
        dues = [next_change_in(entity.attributes, now, activity.template.lead_min)
                for activity, entity in self._board.watched("calendar") if entity is not None]
        return min((d for d in dues if d is not None), default=None)

    def pose(self, now: datetime, content: Any) -> HeaderPose:
        shown = self._clock and not isinstance(content, NpIdle)  # the idle face is the clock, at 322 px
        slot = clock_slot(now, self._tz)
        island, compact = self._islands(now, slot, shown)
        clock = clock_pose(slot, docked=island is not None) if shown else None
        return HeaderPose(clock, island, compact)

    def _islands(self, now: datetime, slot: Slot, clock_shown: bool) -> tuple[IslandPose | None, IslandPose | None]:
        key = self.key(now)
        if not isinstance(key.chosen, Selected):
            return None, None
        x0 = MARGIN + slot.width + ISLAND_GAP if clock_shown else MARGIN
        if key.compact is None:
            return self._lone(key.chosen, x0, now), None
        return self._pair(key.chosen, key.compact, x0, now, capped=not clock_shown)

    def _lone(self, chosen: Selected, x0: float, now: datetime) -> IslandPose | None:
        geo = Geometry(x0)
        try:
            drawn = RENDERERS[chosen.activity.template.type](chosen.activity, chosen.entity, geo, now, self._tz,
                                                                  self._logos)
        except Exception as exc:  # a bad value in one entity must not take the card down with it
            _failed(chosen, exc)
            return None
        return IslandPose(geo, drawn, key=chosen.activity.id)

    def _pair(self, primary: Selected, compact: Selected, x0: float, now: datetime,
              capped: bool) -> tuple[IslandPose | None, IslandPose | None]:
        """The primary's pair form beside the compact's richest tier that fits. A compact that cannot be drawn
        leaves the primary alone, as a lone island; a primary that cannot be drawn leaves no island at all."""
        args = (now, self._tz, self._logos)
        try:
            form = TEMPLATES[primary.activity.template.type].pair(primary.activity, primary.entity, *args)
        except Exception as exc:
            _failed(primary, exc)
            return None, None
        x1 = FRAME - MARGIN
        try:
            tiers = TEMPLATES[compact.activity.template.type].compact(compact.activity, compact.entity, *args)
            tier = pick_tier(x1 - x0, form, tiers)
            cgeo = Geometry(x1 - tier.w, x1)
            drawn = IslandPose(cgeo, tier.draw(cgeo), key=compact.activity.id)
        except Exception as exc:
            _failed(compact, exc)
            return self._lone(primary, x0, now), None
        pgeo = primary_geometry(x0, cgeo.x0, form, capped)
        try:
            return IslandPose(pgeo, form.draw(pgeo), key=primary.activity.id), drawn
        except Exception as exc:
            _failed(primary, exc)
            return None, None


def _failed(chosen: Selected, exc: Exception) -> None:
    _LOGGER.warning("activity %s could not be drawn: %s", chosen.activity.id, type(exc).__name__)
