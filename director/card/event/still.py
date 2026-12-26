"""A still of an event card, for previews and snapshots."""

from __future__ import annotations

from director.card.event.model import EventSpec, Song
from director.card.np_feed import NowPlayingLive
from director.card.render import RenderResult


def render_still(spec: EventSpec, song: Song | None, size: int) -> RenderResult:
    raise NotImplementedError


def current_song(live: NowPlayingLive | None, player: str | None) -> Song | None:
    raise NotImplementedError
