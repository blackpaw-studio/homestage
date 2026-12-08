"""What MediaRemote reports, normalised into series, season, episode and episode title. Pure.

MRP sends the title, artist, album and media type, and pyatv's series, season and episode
when the app sets them. Apps that only set a title often pack the episode into it. Each
rule below fills only the fields still empty, in this order:

1. pyatv's series, season and episode, as reported;
2. a title `<Series> · S<n> E<n> — <Episode>` (U+00B7, U+2014) gives all four and becomes the
   episode title;
3. for video, an album `Season <n>` is the season, and the artist is the series only with
   episode evidence (a season or episode number from 1, 2 or the album): a film's artist is
   often its director;
4. a title `<Series> — <Episode>` splits only when its left side is the artist, since film
   titles contain em dashes too.

Music is left alone.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from director.now_playing_state import Sample

COMPOSITE = re.compile(r"^(?P<series>.+) · S(?P<s>\d+) E(?P<e>\d+) — (?P<episode>.+)$")
SEASON_ALBUM = re.compile(r"^Season (\d+)$")
DASH = " — "
VIDEO = frozenset({"video", "tv"})
MAX_DIGITS = 4  # a longer season or episode number is not one; int() of a huge run is also slow


def _number(digits: str) -> int | None:
    return int(digits) if len(digits) <= MAX_DIGITS else None


def _composite(title: str | None) -> tuple[str, int, int, str] | None:
    m = COMPOSITE.match(title or "")
    if m is None:
        return None
    season, episode = _number(m["s"]), _number(m["e"])
    if season is None or episode is None:
        return None
    return m["series"], season, episode, m["episode"]


def normalise(s: Sample) -> Sample:
    """The sample with its series, season, episode and title filled in; `s` itself when nothing applies."""
    if s.media_type == "music":
        return s
    series, season, episode, title = s.series, s.season, s.episode, s.title
    parsed = _composite(title)
    if parsed is not None:
        series = series or parsed[0]
        season = parsed[1] if season is None else season
        episode = parsed[2] if episode is None else episode
        title = parsed[3]
    if s.media_type in VIDEO:
        album = SEASON_ALBUM.match(s.album or "")
        if season is None and album is not None:
            season = _number(album[1])
        if season is not None or episode is not None:
            series = series or s.artist
    if parsed is None and s.artist and title and title.startswith(s.artist + DASH):
        series, title = series or s.artist, title[len(s.artist + DASH):] or title
    if (series, season, episode, title) == (s.series, s.season, s.episode, s.title):
        return s
    return replace(s, series=series, season=season, episode=episode, title=title)
