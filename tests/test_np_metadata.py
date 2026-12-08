"""What MediaRemote reports, normalised into series, season, episode and episode title."""

from __future__ import annotations

from dataclasses import replace

import pytest

from director.np_metadata import normalise
from director.now_playing_state import Sample

BARE = Sample(play_state="playing", app_id="com.example.player", app_name="Example+", title=None, artist=None,
              album=None, series=None, season=None, episode=None, position=10.0, duration=600.0, artwork_id=None)


def video(**kw) -> Sample:
    return replace(BARE, media_type="video", **kw)


def fields(s: Sample) -> tuple:
    return s.series, s.season, s.episode, s.title


def test_pyatv_series_season_and_episode_are_kept() -> None:
    s = video(title="Cardassians", series="Harbor Lights", season=2, episode=5, artist="Someone", album="Season 9")
    assert fields(normalise(s)) == ("Harbor Lights", 2, 5, "Cardassians")


def test_a_composite_title_splits_into_series_season_episode_and_episode_title() -> None:
    s = video(title="Harbor Lights · S2 E5 — The Keeper’s Log")
    assert fields(normalise(s)) == ("Harbor Lights", 2, 5, "The Keeper’s Log")


def test_a_composite_title_fills_only_what_pyatv_left_empty() -> None:
    s = video(title="Harbor Lights · S2 E5 — The Keeper’s Log", series="Harbor Lights: Redux", season=3)
    assert fields(normalise(s)) == ("Harbor Lights: Redux", 3, 5, "The Keeper’s Log")


def test_video_artist_is_the_series_and_a_season_album_is_the_season() -> None:
    s = video(title="The Keeper’s Log", artist="Harbor Lights", album="Season 2")
    assert fields(normalise(s)) == ("Harbor Lights", 2, None, "The Keeper’s Log")


def test_an_album_that_is_not_a_season_is_no_episode_evidence() -> None:
    s = video(title="The Keeper’s Log", artist="Harbor Lights", album="Season Two")
    assert fields(normalise(s)) == (None, None, None, "The Keeper’s Log")


@pytest.mark.parametrize("media_type", ["video", "tv"])
def test_a_film_whose_artist_is_its_director_keeps_its_title_as_the_hero(media_type: str) -> None:
    s = replace(BARE, media_type=media_type, title="Metropolis", artist="Fritz Lang")
    assert fields(normalise(s)) == (None, None, None, "Metropolis")


@pytest.mark.parametrize(("season", "episode"), [(2, 5), (2, None), (None, 5)])
def test_a_season_or_episode_number_from_pyatv_makes_the_artist_the_series(season, episode) -> None:
    s = video(title="Cardassians", artist="Harbor Lights", season=season, episode=episode)
    assert fields(normalise(s)) == ("Harbor Lights", season, episode, "Cardassians")


def test_a_parsed_season_and_episode_is_evidence_but_the_titles_own_series_wins() -> None:
    s = video(title="Harbor Lights · S2 E5 — The Keeper’s Log", artist="Someone Else")
    assert fields(normalise(s)) == ("Harbor Lights", 2, 5, "The Keeper’s Log")


def test_series_dash_episode_splits_only_when_the_left_side_is_the_artist() -> None:
    s = video(title="Harbor Lights — The Keeper’s Log", artist="Harbor Lights")
    assert fields(normalise(s)) == ("Harbor Lights", None, None, "The Keeper’s Log")


@pytest.mark.parametrize("media_type", ["video", None])
def test_a_bare_movie_title_with_an_em_dash_stays_whole(media_type: str | None) -> None:
    s = replace(BARE, media_type=media_type, title="Mission — Final Reckoning")
    assert fields(normalise(s)) == (None, None, None, "Mission — Final Reckoning")


def test_music_artist_and_album_are_untouched() -> None:
    s = replace(BARE, media_type="music", title="Glass Horizon", artist="The Quiet Hours", album="Season 2")
    assert normalise(s) == s
    dashed = replace(s, title="The Quiet Hours — Glass Horizon")
    assert normalise(dashed) == dashed


@pytest.mark.parametrize("title", [
    "Harbor Lights · S2 E5 - The Keeper’s Log",  # ASCII hyphen for the em dash
    "Harbor Lights . S2 E5 — The Keeper’s Log",  # full stop for the middle dot
    "Harbor Lights - S2 E5 - The Keeper’s Log",
    "Harbor Lights · S2E5 — The Keeper’s Log",
])
def test_ascii_lookalikes_do_not_match(title: str) -> None:
    s = video(title=title)
    assert fields(normalise(s)) == (None, None, None, title)


def test_absurd_season_or_episode_numbers_are_left_in_the_title() -> None:
    title = f"Harbor Lights · S{'9' * 5000} E5 — The Keeper’s Log"
    assert normalise(video(title=title)).title == title


def test_nothing_to_normalise_returns_the_sample_unchanged() -> None:
    assert normalise(BARE) is BARE
