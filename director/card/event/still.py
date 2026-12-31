"""A still of an event card, for previews and snapshots."""

from __future__ import annotations

import threading

from PIL import Image

from director.card.event.model import EventSpec, Song
from director.card.event.new_year.scene import Scene as NewYearScene
from director.card.event.scene import SONG_FROM_S, Scene
from director.card.event.song import playing_song
from director.card.event.song_layer import SongLayer, SongView
from director.card.np_feed import NowPlayingLive
from director.card.render import RenderResult

STILL_S = 10.2  # the entrance is over and the number has just formed
_STILLS_KEPT = 4
# A New Year scene draws all its shells before its first frame, which takes seconds and tens of megabytes. So each
# show leaves its still here, by (year, size), and a preview asked for during it draws nothing.
_STILLS: dict[tuple[int, int], Image.Image] = {}
_BUILDING = threading.Lock()  # one New Year scene is made at a time, so a preview waits for the show's


def _keep(key: tuple[int, int], still: Image.Image) -> None:
    while len(_STILLS) >= _STILLS_KEPT:
        del _STILLS[next(iter(_STILLS))]
    _STILLS[key] = still


def build_new_year(year: int, size: int) -> NewYearScene:
    """A scene for a show. Safe on any thread."""
    with _BUILDING:
        scene = NewYearScene(year, size)
        _keep((year, size), scene.still())
    return scene


def _new_year_still(year: int, size: int) -> Image.Image:
    with _BUILDING:
        if (year, size) not in _STILLS:
            _keep((year, size), NewYearScene(year, size).still())
        return _STILLS[year, size].copy()


def render_still(spec: EventSpec, song: Song | None, size: int, year: int | None = None) -> RenderResult:
    """The card at its best moment. New Year's also needs the `year` it greets. Safe on any thread."""
    if spec.kind == "new_year":
        if year is None:
            raise ValueError("a New Year still needs its year")
        return RenderResult(_new_year_still(year, size), None, ())
    layer = None if song is None else SongLayer.build(song)
    return RenderResult(Scene(spec, size).frame(STILL_S, SongView(None, layer, SONG_FROM_S)), None, ())


def current_song(live: NowPlayingLive | None, player: str | None) -> Song | None:
    """What `player` is playing now, for a still; a paused song is left out. Call it on the loop."""
    if live is None or player is None:
        return None
    return playing_song(live.state(player), live.artwork(player))
