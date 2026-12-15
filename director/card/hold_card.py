"""The hold card: spliced into a live session while a source (re)connects.

A fixed info card drawn by the normal renderer on its dark background: the source's name as the
title and one "Reconnecting…" line. It has no rule and no saved source; the splicer shows it only
inside an open session, never while idle.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import tzinfo
from types import MappingProxyType

from director.card.feed import CardFeed, FeedDeps, Renderer
from director.card.render_pool import RenderPool, inline_pool
from director.clock import Clock
from director.ha import EntityData
from director.map_tiles import MapTiles
from director.rules import Card, CardField, CardSource

# Not a slug, so no saved source can ever have this id.
HOLD_CARD_ID = "__hold__"
RECONNECTING = "Reconnecting…"
_STATUS = "director.hold_status"
_MAX_TITLE = 60


def _card(label: str) -> Card:
    title = (label.strip() or "HomeStage")[:_MAX_TITLE]
    return Card(title=title, fields=(CardField(label="Status", entity_id=_STATUS),))


class _View:
    """The HaView the card reads: one fixed status line."""

    connected = True
    home = None

    def entity(self, entity_id: str) -> EntityData | None:
        return EntityData(RECONNECTING, MappingProxyType({})) if entity_id == _STATUS else None

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        return lambda: None


def hold_card_feed(renderer: Renderer, clock: Clock, tz: Callable[[], tzinfo], label: str,
                   pool: RenderPool | None = None) -> CardFeed:
    """A feed of the hold card for the source named `label`. `tz` is accepted for symmetry with
    the test card; the card shows no time."""
    source = CardSource(id="hold-card", name="Hold card", kind="card", card=_card(label))
    deps = FeedDeps(renderer=renderer, ha=_View(), images=None, tiles=None, clock=clock,
                    map_tiles=MapTiles(), api_key=None, pool=inline_pool() if pool is None else pool)
    return CardFeed(source, deps)
