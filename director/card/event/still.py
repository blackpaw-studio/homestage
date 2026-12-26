"""A still of an event card, for previews and snapshots."""

from __future__ import annotations

from director.card.event.model import EventSpec, Song
from director.card.event.scene import SONG_FROM_S, Scene
from director.card.event.song import playing_song
from director.card.event.song_layer import SongLayer, SongView
from director.card.np_feed import NowPlayingLive
from director.card.render import RenderResult

STILL_S = 10.2  # the entrance is over and the number has just formed


def render_still(spec: EventSpec, song: Song | None, size: int) -> RenderResult:
    """The card at its best moment. Safe on any thread."""
    layer = None if song is None else SongLayer.build(song)
    return RenderResult(Scene(spec, size).frame(STILL_S, SongView(None, layer, SONG_FROM_S)), None, ())


def current_song(live: NowPlayingLive | None, player: str | None) -> Song | None:
    """What `player` is playing now, for a still; a paused song is left out. Call it on the loop."""
    if live is None or player is None:
        return None
    return playing_song(live.state(player), live.artwork(player))
