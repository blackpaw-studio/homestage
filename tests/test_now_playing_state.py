"""The Now Playing state reducer: what changed, and whether it wakes the runner or redraws the card."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from director.apple_tv_pyatv import Sample
from director.now_playing_state import (
    NOTHING,
    ArtworkLoaded,
    AuthFailed,
    Changed,
    Connected,
    Connecting,
    Lost,
    NpState,
    Poll,
    Push,
    Reset,
    reduce,
)

T0 = datetime(2026, 12, 7, 21, tzinfo=timezone.utc)
TV = Sample(play_state="playing", app_id="com.apple.TVWatchList", app_name="TV", title="Woe’s Hollow", artist=None,
            album=None, series="Severance", season=2, episode=4, position=1394.0, duration=2462.0, artwork_id="art-1")
NAMES = {"com.apple.TVWatchList": "Apple TV"}


def connected() -> NpState:
    state, _ = reduce(NpState(), Connected(), NAMES)
    return state


def test_connecting_then_connected_wakes_on_the_status_change():
    state, changed = reduce(NpState(), Connecting(), NAMES)
    assert (state.status, changed) == ("connecting", NOTHING)
    state, changed = reduce(state, Connected(), NAMES)
    assert state.status == "connected" and state.play_state == "unknown" and changed.wake


def test_a_push_sets_the_metadata_and_wakes_and_renders():
    state, changed = reduce(connected(), Push(TV, T0), NAMES)
    assert changed == Changed(wake=True, render=True)
    assert (state.play_state, state.app_id, state.title, state.series, state.season, state.episode) == (
        "playing", "com.apple.TVWatchList", "Woe’s Hollow", "Severance", 2, 4)
    assert (state.position, state.duration, state.artwork_hash, state.updated_at) == (1394.0, 2462.0, "art-1", T0)


def test_a_push_is_normalised_and_keeps_its_media_type():
    composite = replace(TV, title="Harbor Lights · S2 E5 — The Keeper’s Log", series=None, season=None, episode=None,
                        media_type="video")
    state, _ = reduce(connected(), Push(composite, T0), NAMES)
    assert (state.series, state.season, state.episode, state.title, state.media_type) == (
        "Harbor Lights", 2, 5, "The Keeper’s Log", "video")


def test_the_app_list_name_wins_over_the_mrp_name():
    state, _ = reduce(connected(), Push(TV, T0), NAMES)
    assert state.app_name == "Apple TV"
    state, _ = reduce(connected(), Push(TV, T0), {})
    assert state.app_name == "TV"


def test_push_then_poll_with_the_same_data_changes_nothing():
    state, _ = reduce(connected(), Push(TV, T0), NAMES)
    again, changed = reduce(state, Poll(TV, T0 + timedelta(seconds=15)), NAMES)
    assert changed == NOTHING and again == state


def test_a_position_only_change_renders_without_waking():
    state, _ = reduce(connected(), Push(TV, T0), NAMES)
    later, changed = reduce(state, Poll(replace(TV, position=1409.0), T0 + timedelta(seconds=15)), NAMES)
    assert changed == Changed(wake=False, render=True)
    assert (later.position, later.updated_at) == (1409.0, T0 + timedelta(seconds=15))


@pytest.mark.parametrize("change", [{"play_state": "paused"}, {"app_id": "com.netflix.Netflix"}])
def test_a_play_state_or_app_change_wakes(change):
    state, _ = reduce(connected(), Push(TV, T0), NAMES)
    _, changed = reduce(state, Push(replace(TV, **change), T0), NAMES)
    assert changed.wake and changed.render


def test_a_title_change_renders_without_waking():
    state, _ = reduce(connected(), Push(TV, T0), NAMES)
    _, changed = reduce(state, Push(replace(TV, title="Hello, Ms. Cobel", artwork_id="art-2"), T0), NAMES)
    assert changed == Changed(wake=False, render=True)


def test_lost_makes_the_state_unknown_and_clears_the_metadata():
    state, _ = reduce(connected(), Push(TV, T0), NAMES)
    lost, changed = reduce(state, Lost(), NAMES)
    assert lost == NpState(status="connecting") and changed.wake and changed.render


def test_auth_failed_is_needs_repair_and_sticky_until_reset():
    state, _ = reduce(connected(), Push(TV, T0), NAMES)
    broken, changed = reduce(state, AuthFailed(), NAMES)
    assert broken == NpState(status="needs_repair") and changed.wake
    for event in (Connecting(), Connected(), Push(TV, T0), Poll(TV, T0), Lost()):
        after, changed = reduce(broken, event, NAMES)
        assert after == broken and changed == NOTHING
    reset, changed = reduce(broken, Reset(), NAMES)
    assert reset == NpState() and changed.wake


def test_artwork_loaded_renders_only_for_the_current_artwork():
    state, _ = reduce(connected(), Push(TV, T0), NAMES)
    assert reduce(state, ArtworkLoaded("art-1"), NAMES) == (state, Changed(wake=False, render=True))
    assert reduce(state, ArtworkLoaded("art-0"), NAMES) == (state, NOTHING)


def test_samples_before_connected_still_count():
    """A push can arrive before the service records the connect: it implies a live link."""
    state, changed = reduce(NpState(), Push(TV, T0), NAMES)
    assert state.status == "connected" and state.play_state == "playing" and changed.wake
