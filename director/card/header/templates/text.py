"""The text template: a symbol in the accent colour, then a fixed title over a subtitle (both ellipsized).

The subtitle is the entity's state, one of its attributes, or the time since its state last changed
("Open for 14 min").
"""

from __future__ import annotations

from datetime import datetime, tzinfo

from director.activities.logos import Logos
from director.activities.model import Activity, TextTemplate, subtitle_attribute
from director.card.fonts import SEMIBOLD
from director.card.format import field_value, humanize_code, span
from director.card.header.glyphs import symbol_prims
from director.card.header.island import Content, Geometry
from director.card.header.pair import CompactTier, PairPrimary
from director.card.header.shapes import T
from director.card.header.templates.forms import glyph_tiers, two_lines
from director.card.header.tokens import BLUE, BODY, EDGE, ISLAND_FILL, LABEL, SECONDARY, SYMBOL, SYMBOL_GAP, TITLE
from director.card.header.type import ellipsize
from director.card.layout import GOLD
from director.ha import EntityData

ACCENT = GOLD
KEYLINE_ALPHA = 0.40
JUST_NOW_S = 60


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def since_change(entity: EntityData, now: datetime) -> str:
    """"Open for 14 min": the state, then how long it has held. Without a `last_changed`, the state alone."""
    state = _sentence(humanize_code(entity.state))
    if entity.last_changed is None:
        return state
    seconds = (now - entity.last_changed).total_seconds()
    return f"{state} just now" if seconds < JUST_NOW_S else f"{state} for {span(seconds)}"


def subtitle(template: TextTemplate, entity: EntityData, now: datetime, tz: tzinfo) -> str:
    if template.subtitle == "since_change":
        return since_change(entity, now)
    return _sentence(field_value(entity, subtitle_attribute(template.subtitle), now, tz) or "")


def content(activity: Activity, entity: EntityData, geo: Geometry, now: datetime, tz: tzinfo, _logos: Logos) -> Content:
    template = activity.template
    assert isinstance(template, TextTemplate)
    b1, b2 = geo.lines()
    tx = geo.x0 + EDGE + SYMBOL + SYMBOL_GAP
    width = geo.x1 - EDGE - tx
    title = ellipsize(template.title, TITLE, SEMIBOLD, width)
    detail = ellipsize(subtitle(template, entity, now, tz), BODY, SEMIBOLD, width)
    symbol = symbol_prims(template.symbol, geo.x0 + EDGE + SYMBOL / 2, geo.cy, SYMBOL, ACCENT, ISLAND_FILL, LABEL, BLUE)
    texts = [T(tx, b1, TITLE, SEMIBOLD, LABEL, title)]
    if detail:
        texts.append(T(tx, b2, BODY, SEMIBOLD, SECONDARY, detail))
    return Content((*symbol, *texts), ACCENT, KEYLINE_ALPHA)


def pair(activity: Activity, entity: EntityData, now: datetime, tz: tzinfo, _logos: Logos) -> PairPrimary:
    """Title over subtitle at the pair's type, with no symbol."""
    template = activity.template
    assert isinstance(template, TextTemplate)
    return two_lines(template.title, subtitle(template, entity, now, tz), ACCENT, KEYLINE_ALPHA)


def compact(activity: Activity, entity: EntityData, _now: datetime, _tz: tzinfo,
            _logos: Logos) -> tuple[CompactTier, ...]:
    """The symbol and the state ("Open"), then the symbol alone."""
    template = activity.template
    assert isinstance(template, TextTemplate)
    return glyph_tiers(template.symbol, ACCENT, (_sentence(humanize_code(entity.state)),))
