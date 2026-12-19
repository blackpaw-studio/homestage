"""The now_playing template: the artwork, the title over its artist (or series and episode) and a progress bar.

The island reads `now_playing.*` entities (`director.activities.now_playing_entities`): `title`, `artist`, `series`,
`season`, `episode`, `position` (sampled at `updated_at`), `duration` and the pictures `artwork` and `icon`. The bar
is drawn only when the length is known; while paused it holds still and dims, as the Now Playing card's does. With no
artwork the app's icon stands in, and with neither a plain tile.

The bar's fill is quantised to BAR_STEPS, whatever its width, so the header knows when a repaint is due
(`progress_step`, `next_step_in`): a long film repaints every few seconds, not every second.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime, tzinfo
from typing import Any

from director.activities.logos import Logos
from director.activities.model import Activity, NowPlayingTemplate
from director.activities.now_playing_entities import Art
from director.card.fonts import SEMIBOLD
from director.card.header.island import Content, Geometry, Wash
from director.card.header.pair import CompactTier, PairPrimary
from director.card.header.shapes import Logo, Prim, R, T
from director.card.header.templates.forms import COMPACT_KEYLINE_ALPHA, two_lines
from director.card.header.tokens import (
    C_GAP, C_LEAD, C_TRAIL, C_VALUE, DESCENDER, EDGE, ISLAND_H, LABEL, P_TITLE, SECONDARY,
)
from director.card.header.type import cap, ellipsize, measure
from director.card.layout import GOLD
from director.card.np_layout import PAUSED_ALPHA, TRACK_ALPHA, WHITE
from director.ha import EntityData

ACCENT = GOLD  # with no cover tint
KEYLINE_ALPHA = 0.40
WASH_STRENGTH, WASH_REACH = 0.16, 0.30  # the tint's soft wash behind the artwork: low, and short of the title
ART = 96  # the artwork tile: 26 px in from the capsule's top and bottom
ART_GAP = 22  # artwork → text
ART_RADIUS = ART * 0.22
TILE_FILL = "#2c2c2e"  # the tile with no artwork and no icon
TITLE_PX, SECOND_PX = P_TITLE, 36  # one step down from the other islands' type, to make room for the bar
TEXT_GAP, BAR_GAP, BAR_H = 10, 12, 8
BAR_STEPS = 640  # the fill's resolution; the widest bar is a little under this many px
STEP_MARGIN_S = 0.01  # a step is "due" just after it starts, so the repaint sees the new step
C_ART = 76  # the compact's artwork, and the artwork-only compact's
C_ART_ONLY = 84
C_TITLE_LONG, C_TITLE_SHORT = 280, 150  # the compact's title tiers: the most it may take
C_BAR_H, C_BAR_GAP = 6, 16  # the compact's bar: slimmer than the island's, under the title and as wide as it


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _duration(attributes: Mapping[str, Any]) -> float | None:
    duration = _number(attributes.get("duration"))
    return duration if duration is not None and duration > 0 else None


def live_position(attributes: Mapping[str, Any], state: str, now: datetime) -> float:
    """Where the item is at `now`: the sampled position, moved on by the time since while playing and held to the
    item's length."""
    position = _number(attributes.get("position")) or 0.0
    sampled = attributes.get("updated_at")
    if state == "playing" and isinstance(sampled, datetime):
        position += max(0.0, (now - sampled).total_seconds())
    duration = _duration(attributes)
    return max(0.0, position if duration is None else min(position, duration))


def progress_step(attributes: Mapping[str, Any], state: str, now: datetime) -> int | None:
    """The bar's fill in 0..BAR_STEPS; None when the length is not known (no bar)."""
    duration = _duration(attributes)
    if duration is None:
        return None
    return min(BAR_STEPS, int(live_position(attributes, state, now) / duration * BAR_STEPS))


def next_step_in(attributes: Mapping[str, Any], state: str, now: datetime) -> float | None:
    """Seconds until the bar next moves; None while it cannot (paused, no length, or at the end)."""
    step = progress_step(attributes, state, now)
    duration = _duration(attributes)
    if state != "playing" or step is None or duration is None or step >= BAR_STEPS:
        return None
    return (step + 1) * duration / BAR_STEPS - live_position(attributes, state, now) + STEP_MARGIN_S


def second_line(attributes: Mapping[str, Any]) -> str | None:
    """The artist; else the series with its `S2·E5`; else nothing."""
    if (artist := _text(attributes.get("artist"))) is not None:
        return artist
    season, episode = _number(attributes.get("season")), _number(attributes.get("episode"))
    place = "·".join(f"{mark}{int(n)}" for mark, n in (("S", season), ("E", episode)) if n is not None)
    return " · ".join(part for part in (_text(attributes.get("series")), place or None) if part) or None


def _title(attributes: Mapping[str, Any]) -> str:
    return _text(attributes.get("title")) or ""


def _art(attributes: Mapping[str, Any], cx: float, cy: float, size: float) -> tuple[Prim, ...]:
    """The artwork, else the app's icon, else a plain tile: a square of `size` centred on (cx, cy)."""
    pic = next((a for a in (attributes.get("artwork"), attributes.get("icon")) if isinstance(a, Art)), None)
    if pic is not None:
        return (Logo(cx, cy, size, pic.key, pic.pixels),)
    return (R(cx - size / 2, cy - size / 2, size, size, size * 0.22, TILE_FILL),)


def _stack(geo: Geometry, has_second: bool, has_bar: bool) -> tuple[float, float, float]:
    """Baselines of the title and the second line, and the bar's top, of a block centred on the capsule. A line that
    is absent still returns a position (unused), so the caller only draws what it has."""
    cap_title, cap_second, descent = cap(TITLE_PX), cap(SECOND_PX), DESCENDER * SECOND_PX
    block = cap_title
    block += TEXT_GAP + cap_second + descent if has_second else 0
    block += BAR_GAP + BAR_H if has_bar else 0
    base = geo.cy - block / 2 + cap_title
    second = base + TEXT_GAP + cap_second
    bar = (second + descent if has_second else base) + BAR_GAP
    return base, second, bar


def _accent(attributes: Mapping[str, Any]) -> str:
    """The cover's tint as a hex color, else gold."""
    tint = attributes.get("tint")
    return ACCENT if tint is None else "#{:02x}{:02x}{:02x}".format(*tint)


def _bar(x: float, y: float, w: float, step: int, playing: bool, accent: str, h: float = BAR_H) -> list[Prim]:
    bar = [R(x, y, w, h, h / 2, WHITE, TRACK_ALPHA)]
    if step > 0:
        fill = max(w * step / BAR_STEPS, h)
        bar.append(R(x, y, fill, h, h / 2, *((accent, 1.0) if playing else (WHITE, PAUSED_ALPHA))))
    return bar


def content(activity: Activity, entity: EntityData, geo: Geometry, now: datetime, tz: tzinfo, _logos: Logos) -> Content:
    assert isinstance(activity.template, NowPlayingTemplate)
    attributes = entity.attributes
    tx = geo.x0 + EDGE + ART + ART_GAP
    width = geo.x1 - EDGE - tx
    second = second_line(attributes)
    step = progress_step(attributes, entity.state, now)
    b1, b2, bar_top = _stack(geo, second is not None, step is not None)
    accent = _accent(attributes)
    prims: list[Prim] = [*_art(attributes, geo.x0 + EDGE + ART / 2, geo.cy, ART),
                         T(tx, b1, TITLE_PX, SEMIBOLD, LABEL, ellipsize(_title(attributes), TITLE_PX, SEMIBOLD, width))]
    if second is not None:
        prims.append(T(tx, b2, SECOND_PX, SEMIBOLD, SECONDARY, ellipsize(second, SECOND_PX, SEMIBOLD, width)))
    if step is not None:
        prims.extend(_bar(tx, bar_top, width, step, entity.state == "playing", accent))
    washes = () if attributes.get("tint") is None else (Wash(accent, "left", WASH_STRENGTH, WASH_REACH),)
    return Content(tuple(prims), accent, KEYLINE_ALPHA, washes)


def pair(activity: Activity, entity: EntityData, now: datetime, tz: tzinfo, _logos: Logos) -> PairPrimary:
    """The title over its second line at the pair's type, with no artwork or bar."""
    assert isinstance(activity.template, NowPlayingTemplate)
    return two_lines(_title(entity.attributes), second_line(entity.attributes) or "", _accent(entity.attributes), KEYLINE_ALPHA)


def _titled_tier(attributes: Mapping[str, Any], title: str, step: int | None, playing: bool) -> CompactTier:
    accent = _accent(attributes)
    lead = C_LEAD + C_ART + C_GAP
    text_w = measure(title, C_VALUE, SEMIBOLD)

    def draw(geo: Geometry) -> Content:
        tx = geo.x0 + lead
        art = _art(attributes, geo.x0 + C_LEAD + C_ART / 2, geo.cy, C_ART)
        if step is None:
            return Content((*art, T(tx, geo.cy + cap(C_VALUE) / 2, C_VALUE, SEMIBOLD, LABEL, title)),
                           accent, COMPACT_KEYLINE_ALPHA)
        block = cap(C_VALUE) + C_BAR_GAP + C_BAR_H  # the title over its bar, centred on the capsule
        base = geo.cy - block / 2 + cap(C_VALUE)
        return Content((*art, T(tx, base, C_VALUE, SEMIBOLD, LABEL, title),
                        *_bar(tx, base + C_BAR_GAP, text_w, step, playing, accent, C_BAR_H)),
                       accent, COMPACT_KEYLINE_ALPHA)

    return CompactTier(lead + text_w + C_TRAIL, True, draw)


def _art_only_tier(attributes: Mapping[str, Any]) -> CompactTier:
    def draw(geo: Geometry) -> Content:
        return Content(_art(attributes, geo.x0 + geo.w / 2, geo.cy, C_ART_ONLY), _accent(attributes), COMPACT_KEYLINE_ALPHA)

    return CompactTier(ISLAND_H, False, draw)


def compact(activity: Activity, entity: EntityData, now: datetime, _tz: tzinfo,
            _logos: Logos) -> tuple[CompactTier, ...]:
    """The artwork and a truncated title over a slim progress bar (when the length is known), a shorter title, then
    the artwork alone."""
    assert isinstance(activity.template, NowPlayingTemplate)
    title = _title(entity.attributes)
    shown = dict.fromkeys(ellipsize(title, C_VALUE, SEMIBOLD, limit) for limit in (C_TITLE_LONG, C_TITLE_SHORT))
    step = progress_step(entity.attributes, entity.state, now)
    playing = entity.state == "playing"
    return (*(_titled_tier(entity.attributes, s, step, playing) for s in shown if s), _art_only_tier(entity.attributes))
