"""The pure mapping from an HA media_player entity to a Now Playing event, app key and artwork path."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from director.ha import EntityData
from director.ha_media import app_key, app_label, artwork_path, to_event
from director.now_playing_state import Lost, NpState, Push, reduce

T0 = datetime(2026, 12, 8, 21, tzinfo=timezone.utc)
PLAYER = "media_player.kitchen_speaker"
PICTURE = f"/api/media_player_proxy/{PLAYER}?token=fake&cache=1"
ATTRS = {"friendly_name": "Kitchen Speaker", "media_title": "Tidewater", "media_artist": "The Harbor Lights",
         "media_album_name": "Low Tide", "media_content_type": "music", "media_duration": 241,
         "media_position": 63.5, "media_position_updated_at": "2026-12-08T20:59:30+00:00",
         "entity_picture": PICTURE}


def event(state: str = "playing", connected: bool = True, **attrs):
    return to_event(PLAYER, EntityData(state, {**ATTRS, **attrs}), connected, T0)


def sample(state: str = "playing", **attrs):
    ev = event(state, **attrs)
    assert isinstance(ev, Push)
    return ev.sample


@pytest.mark.parametrize("ha_state, play_state", [
    ("playing", "playing"), ("buffering", "loading"), ("paused", "paused"),
    ("idle", "idle"), ("on", "idle"), ("off", "idle"), ("standby", "idle"), ("something_new", "idle"),
])
def test_ha_states_map_to_play_states(ha_state, play_state):
    assert sample(ha_state).play_state == play_state


@pytest.mark.parametrize("ha_state", ["playing", "buffering", "paused"])
@pytest.mark.parametrize("title", [None, "", "   "])
def test_a_player_without_a_title_is_idle(ha_state, title):
    attrs = {k: v for k, v in ATTRS.items() if k != "media_title"}
    if title is not None:
        attrs["media_title"] = title
    ev = to_event(PLAYER, EntityData(ha_state, attrs), True, T0)
    assert ev.sample.play_state == "idle"


def test_the_fields_map_from_the_attributes():
    s = sample(media_series_title="Harbor Nights", media_season=2, media_episode=5)
    assert (s.title, s.artist, s.album, s.series, s.season, s.episode, s.duration, s.position, s.artwork_id) == (
        "Tidewater", "The Harbor Lights", "Low Tide", "Harbor Nights", 2, 5, 241.0, 63.5, PICTURE)
    assert s.app_name == "Kitchen Speaker" and s.app_id == "ha.kitchen_speaker"


def test_the_sample_is_dated_by_media_position_updated_at_else_now():
    assert event().at == datetime(2026, 12, 8, 20, 59, 30, tzinfo=timezone.utc)
    assert event(media_position_updated_at=None).at == T0
    assert event(media_position_updated_at="not a date").at == T0
    assert event(media_position_updated_at="2026-12-08T20:59:30").at == T0  # naive: no zone, not trusted
    assert event(media_position_updated_at=(T0 + timedelta(hours=1)).isoformat()).at == T0  # future


@pytest.mark.parametrize("content_type, media_type", [
    ("music", "music"), ("video", "video"), ("movie", "video"), ("tvshow", "video"), ("episode", "video"),
    ("podcast", None), (None, None), (7, None),
])
def test_media_content_type_maps_to_media_type(content_type, media_type):
    assert sample(media_content_type=content_type).media_type == media_type


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, True, "12", None, [1]])
def test_bad_numbers_are_none(bad):
    s = sample(media_duration=bad, media_position=bad)
    assert s.duration is None and s.position is None


@pytest.mark.parametrize("value, expected", [(3, 3), ("3", 3), (-1, None), (True, None), ("S3", None),
                                             (99999, None), (2.0, None)])
def test_season_and_episode_are_small_whole_numbers(value, expected):
    s = sample(media_content_type="tvshow", media_season=value, media_episode=value)
    assert s.season == expected and s.episode == expected


def test_non_string_text_attributes_are_none():
    s = sample(media_artist=5, media_album_name={"x": 1})
    assert s.artist is None and s.album is None


@pytest.mark.parametrize("data, connected", [
    (EntityData("unavailable", ATTRS), True),
    (None, True),
    (EntityData("playing", ATTRS), False),
])
def test_unavailable_missing_or_ha_down_is_lost(data, connected):
    assert isinstance(to_event(PLAYER, data, connected, T0), Lost)
    state, _ = reduce(NpState(status="connected", play_state="playing"), to_event(PLAYER, data, connected, T0), {})
    assert state.status != "connected" and not state.playing


def test_after_reduce_a_playing_player_is_connected_and_playing():
    state, changed = reduce(NpState(), event(), {})
    assert state.playing and state.title == "Tidewater" and changed.wake


def test_after_reduce_an_episode_title_is_still_split():
    ev = event(media_content_type="episode", media_title="Harbor Nights · S2 E5 — The Keeper’s Log",
               media_artist=None)
    state, _ = reduce(NpState(), ev, {})
    assert (state.series, state.season, state.episode, state.title) == (
        "Harbor Nights", 2, 5, "The Keeper’s Log")


# ---- app identity -----------------------------------------------------------------------------


@pytest.mark.parametrize("attrs, key", [
    ({"app_id": "com.spotify.client"}, "com.spotify.client"),
    ({}, "ha.kitchen_speaker"),
    ({"app_id": None}, "ha.kitchen_speaker"),
    ({"app_id": "bad id"}, "ha.kitchen_speaker"),
    ({"app_id": "x" * 200}, "ha.kitchen_speaker"),
    ({"app_id": "../etc"}, "ha.kitchen_speaker"),
])
def test_app_key_is_a_bundle_id_else_a_synthetic_player_key(attrs, key):
    assert app_key(PLAYER, attrs) == key


@pytest.mark.parametrize("attrs, label", [
    ({"app_name": "Spotify", "source": "Line in", "friendly_name": "Kitchen"}, "Spotify"),
    ({"app_name": "", "source": "Line in", "friendly_name": "Kitchen"}, "Line in"),
    ({"source": 3, "friendly_name": "Kitchen"}, "Kitchen"),
    ({}, None),
])
def test_app_label_is_app_name_then_source_then_friendly_name(attrs, label):
    assert app_label(attrs) == label


# ---- artwork path (the SSRF guard) -----------------------------------------------------------


@pytest.mark.parametrize("picture", [
    f"/api/media_player_proxy/{PLAYER}?token=abc&cache=123",
    f"/api/media_player_proxy/{PLAYER}",
])
def test_the_player_proxy_path_is_accepted_without_its_query(picture):
    assert artwork_path(PLAYER, picture) == f"/api/media_player_proxy/{PLAYER}"


@pytest.mark.parametrize("picture", [
    f"http://evil.example/api/media_player_proxy/{PLAYER}",
    f"https://ha.example/api/media_player_proxy/{PLAYER}",
    f"//evil.example/api/media_player_proxy/{PLAYER}",
    "/api/media_player_proxy/media_player.other_speaker?token=x",
    f"/api/media_player_proxy/{PLAYER}/../../config",
    f"/api/media_player_proxy/{PLAYER}%2f..%2f..",
    "/api/media_player_proxy/%2e%2e/config",
    f"/api/media_player_proxy\\{PLAYER}",
    f"\\\\evil.example/api/media_player_proxy/{PLAYER}",
    "/api/image_proxy/image.front_door",
    f"api/media_player_proxy/{PLAYER}",
    "",
    None,
    7,
])
def test_anything_but_this_players_proxy_path_is_rejected(picture):
    assert artwork_path(PLAYER, picture) is None


def test_a_bad_entity_id_never_yields_a_path():
    assert artwork_path("media_player.a/../b", "/api/media_player_proxy/media_player.a/../b") is None


def test_a_rejected_picture_leaves_no_artwork_id():
    assert sample(entity_picture="https://cdn.example/art.jpg").artwork_id is None


@pytest.mark.parametrize("picture", ["http://[bad/api/media_player_proxy/x", "//[::1/x", "http://h:99999999/x"])
def test_a_malformed_url_is_rejected_not_raised(picture):
    assert artwork_path(PLAYER, picture) is None
    assert sample(entity_picture=picture).artwork_id is None


def test_a_remotely_accessible_player_falls_back_to_its_local_proxy_picture():
    local = f"/api/media_player_proxy/{PLAYER}?token=abc&cache=9"
    s = sample(entity_picture="https://cdn.example/art.jpg", entity_picture_local=local)
    assert s.artwork_id == local
    assert sample(entity_picture="https://cdn.example/art.jpg",
                  entity_picture_local="/api/media_player_proxy/media_player.other").artwork_id is None
    assert sample(entity_picture_local=local).artwork_id == PICTURE  # the proxy picture wins when valid
