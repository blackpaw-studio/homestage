"""Island templates: for each activity template that can be drawn, its lone island (`content`), its shortened form
as the primary of a pair (`pair`) and its compact pill's tiers (`compact`, richest first).

A template missing from `TEMPLATES` is accepted by settings but never selected for the header, so the activity
falls through to the next one.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, tzinfo

from director.activities.logos import Logos
from director.activities.model import Activity
from director.card.header.island import Content, Geometry
from director.card.header.pair import CompactTier, PairPrimary
from director.card.header.templates import alert, calendar, now_playing, rain, score, text
from director.ha import EntityData

Renderer = Callable[[Activity, EntityData, Geometry, datetime, tzinfo, Logos], Content]
PairForm = Callable[[Activity, EntityData, datetime, tzinfo, Logos], PairPrimary]
CompactForms = Callable[[Activity, EntityData, datetime, tzinfo, Logos], tuple[CompactTier, ...]]


@dataclass(frozen=True)
class Template:
    content: Renderer
    pair: PairForm
    compact: CompactForms


TEMPLATES: dict[str, Template] = {
    "alert": Template(alert.content, alert.pair, alert.compact),
    "calendar": Template(calendar.content, calendar.pair, calendar.compact),
    "now_playing": Template(now_playing.content, now_playing.pair, now_playing.compact),
    "rain": Template(rain.content, rain.pair, rain.compact),
    "score": Template(score.content, score.pair, score.compact),
    "text": Template(text.content, text.pair, text.compact),
}
RENDERERS: dict[str, Renderer] = {k: t.content for k, t in TEMPLATES.items()}
