"""The setup wizard's test card: "HomeStage is connected", drawn by the normal card path.

It is an info card with a fixed definition:
its three fields read from a small static view instead of Home Assistant, and its picture
is a badge drawn here, so the renderer needs no new layout code. The time shows h:mm and
the feed's periodic refresh keeps it current.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import tzinfo
from functools import lru_cache
from types import MappingProxyType

from PIL import Image, ImageDraw

from director.card.feed import CardFeed, FeedDeps, Renderer
from director.card.render_pool import RenderPool, inline_pool
from director.clock import Clock
from director.ha import EntityData
from director.map_tiles import MapTiles
from director.rules import Card, CardField, CardSource

# Not a slug, so no saved source can ever have this id.
TEST_CARD_ID = "__setup_test__"
TITLE = "HomeStage is connected"
_PAIRED_AS, _STREAMING_FROM, _SENT_AT = "director.paired_as", "director.streaming_from", "director.sent_at"
_BADGE_ENTITY = "image.director_badge"
_BADGE_PX = 400
_BADGE_FG, _BADGE_BG = (0xF3, 0xF3, 0xF3), (0x0B, 0x0B, 0x0D)

CARD = Card(
    title=TITLE,
    fields=(CardField(label="Paired as", entity_id=_PAIRED_AS),
            CardField(label="Streaming from", entity_id=_STREAMING_FROM),
            CardField(label="Sent at", entity_id=_SENT_AT)),
    highlight_field=2,
    image_entity=_BADGE_ENTITY,
)
SOURCE = CardSource(id="setup-test", name="Test card", kind="card", card=CARD)


@dataclass(frozen=True)
class TestCardInfo:
    __test__ = False  # not a pytest class

    client_name: str
    bind_ip: str


@lru_cache(maxsize=1)
def badge() -> Image.Image:
    """A light rounded-square slot holding a dark check (the slot's radius comes from the renderer)."""
    image = Image.new("RGB", (_BADGE_PX, _BADGE_PX), _BADGE_FG)
    draw = ImageDraw.Draw(image)
    points = [(112, 208), (172, 268), (292, 140)]  # assets/badge.svg at 2x
    width = 40
    draw.line(points, fill=_BADGE_BG, width=width, joint="curve")
    for x, y in (points[0], points[-1]):  # round caps
        draw.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=_BADGE_BG)
    return image


class _View:
    """The HaView the card reads: who is paired, where video streams from, and the time."""

    connected = True
    home = None

    def __init__(self, clock: Clock, tz: Callable[[], tzinfo], info: Callable[[], TestCardInfo | None]) -> None:
        self._clock, self._tz, self._info = clock, tz, info

    def entity(self, entity_id: str) -> EntityData | None:
        info = self._info()
        values = {
            _PAIRED_AS: None if info is None else info.client_name,
            _STREAMING_FROM: None if info is None else info.bind_ip,
            _SENT_AT: self._clock.now().astimezone(self._tz()).strftime("%-I:%M %p"),
            _BADGE_ENTITY: "badge",
        }
        value = values.get(entity_id)
        return None if value is None else EntityData(value, MappingProxyType({}))

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        return lambda: None


class _BadgeImages:
    async def get(self, entity_id: str, state_key: str) -> Image.Image | None:
        return badge() if entity_id == _BADGE_ENTITY else None


def test_card_feed(renderer: Renderer, clock: Clock, tz: Callable[[], tzinfo],
                   info: Callable[[], TestCardInfo | None], pool: RenderPool | None = None) -> CardFeed:
    """A feed of the test card; `info` is read at every render (the receiver under test)."""
    deps = FeedDeps(renderer=renderer, ha=_View(clock, tz, info), images=_BadgeImages(), tiles=None, clock=clock,
                    map_tiles=MapTiles(), api_key=None, pool=inline_pool() if pool is None else pool)
    return CardFeed(SOURCE, deps)


test_card_feed.__test__ = False  # type: ignore[attr-defined]  # not a pytest test
