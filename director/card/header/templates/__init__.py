"""Island templates: one `content` function per activity template that can be drawn.

A template missing from `RENDERERS` is accepted by settings but never selected for the header, so the activity
falls through to the next one.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, tzinfo

from director.activities.logos import Logos
from director.activities.model import Activity
from director.card.header.island import Content, Geometry
from director.card.header.templates import alert, rain, score, text
from director.ha import EntityData

Renderer = Callable[[Activity, EntityData, Geometry, datetime, tzinfo, Logos], Content]

RENDERERS: dict[str, Renderer] = {"alert": alert.content, "rain": rain.content, "score": score.content,
                                  "text": text.content}
