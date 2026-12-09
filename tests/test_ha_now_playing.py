"""HaNowPlaying: an HA media player's Now Playing state, kept current from HA's live updates."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from PIL import Image

from director.ha import EntityData
from director.ha_now_playing import HaNowPlaying, NowPlayingHub
from director.now_playing_state import NpState
from tests.fakes import FakeClock

T0 = datetime(2026, 12, 8, 21, tzinfo=timezone.utc)
KITCHEN = "media_player.kitchen_speaker"
DEN = "media_player.den_tv"
PICTURE = f"/api/media_player_proxy/{KITCHEN}?token=fake&cache=1"
PLAYING = {"friendly_name": "Kitchen Speaker", "media_title": "Tidewater", "media_artist": "The Harbor Lights",
           "media_content_type": "music", "media_duration": 241, "media_position": 10,
           "app_name": "Radio", "entity_picture": PICTURE}


class StubHa:
    def __init__(self) -> None:
        self.connected = True
        self.data: dict[str, EntityData] = {}
        self.listeners: list = []

    def entity(self, entity_id: str) -> EntityData | None:
        return self.data.get(entity_id) if self.connected else None

    def add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def set(self, entity_id: str, state: str, **attrs) -> None:
        self.data[entity_id] = EntityData(state, attrs)
        for listener in tuple(self.listeners):
            listener()


class StubArt:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.image: Image.Image | None = Image.new("RGB", (8, 8), (1, 2, 3))

    async def get(self, entity_id: str, picture: str) -> Image.Image | None:
        self.calls.append((entity_id, picture))
        return self.image


@pytest.fixture
async def env():
    ha, art, clock = StubHa(), StubArt(), FakeClock(T0)
    wakes: list[int] = []
    players = {KITCHEN}
    np = HaNowPlaying(ha, art, clock, lambda: wakes.append(1), lambda: frozenset(players))
    renders: list[str] = []
    np.add_listener(renders.append)
    np.start()
    yield ha, art, np, wakes, renders, players
    await np.close()


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_a_playing_player_shows_its_title_and_its_name(env):
    ha, _, np, wakes, renders, _ = env
    ha.set(KITCHEN, "playing", **PLAYING)
    state = np.state(KITCHEN)
    assert state.playing and state.title == "Tidewater" and state.app_name == "Radio"
    assert np.name(KITCHEN) == "Kitchen Speaker"
    assert wakes and renders[-1] == KITCHEN
    assert np.snapshot() == {KITCHEN: state}


async def test_a_title_appearing_wakes_and_a_position_tick_only_redraws(env):
    ha, _, np, wakes, renders, _ = env
    ha.set(KITCHEN, "playing", **{**PLAYING, "media_title": None})
    assert np.state(KITCHEN).play_state == "idle"
    wakes.clear()
    ha.set(KITCHEN, "playing", **PLAYING)
    assert np.state(KITCHEN).playing and wakes
    wakes.clear()
    renders.clear()
    ha.set(KITCHEN, "playing", **{**PLAYING, "media_position": 40})
    assert not wakes and renders == [KITCHEN]


async def test_artwork_is_fetched_once_per_picture_then_shown(env):
    ha, art, np, _, renders, _ = env
    ha.set(KITCHEN, "playing", **PLAYING)
    assert np.artwork(KITCHEN) is None
    ha.set(KITCHEN, "playing", **{**PLAYING, "media_position": 20})
    await settle()
    assert art.calls == [(KITCHEN, PICTURE)]
    assert np.artwork(KITCHEN) is art.image and renders[-1] == KITCHEN
    ha.set(KITCHEN, "playing", **{**PLAYING, "media_position": 30})
    await settle()
    assert len(art.calls) == 1


async def test_a_new_picture_drops_the_old_art_until_its_own_arrives(env):
    ha, art, np, _, _, _ = env
    ha.set(KITCHEN, "playing", **PLAYING)
    await settle()
    art.image = None
    ha.set(KITCHEN, "playing", **{**PLAYING, "media_title": "Undertow", "entity_picture": PICTURE + "2"})
    await settle()
    assert np.artwork(KITCHEN) is None


async def test_unavailable_or_ha_down_is_not_connected(env):
    ha, _, np, _, _, _ = env
    ha.set(KITCHEN, "playing", **PLAYING)
    ha.set(KITCHEN, "unavailable")
    assert np.state(KITCHEN).status != "connected" and not np.state(KITCHEN).playing
    ha.set(KITCHEN, "playing", **PLAYING)
    ha.connected = False
    for listener in ha.listeners:
        listener()
    assert np.state(KITCHEN).status != "connected"


async def test_a_player_removed_from_settings_is_dropped_on_reconcile(env):
    ha, _, np, _, renders, players = env
    ha.set(KITCHEN, "playing", **PLAYING)
    players.clear()
    players.add(DEN)
    np.reconcile()
    assert np.state(KITCHEN) is None and KITCHEN not in np.snapshot()
    assert np.snapshot() == {DEN: NpState()}
    assert KITCHEN in renders


async def test_apps_seen_playing_are_remembered_unique_and_capped(env):
    ha, _, np, _, _, _ = env
    for i in range(25):
        ha.set(KITCHEN, "playing", **{**PLAYING, "app_name": f"App {i}"})
        ha.set(KITCHEN, "playing", **{**PLAYING, "app_name": f"App {i}", "media_position": 5})
    apps = np.apps(KITCHEN)
    assert len(apps) == 20 and len(set(apps)) == 20
    assert apps[-1] == ("ha.kitchen_speaker", "App 24")
    assert np.apps(DEN) is None


async def test_players_lists_configured_players_present_in_ha_by_synthetic_key(env):
    ha, _, np, _, _, players = env
    players.add(DEN)
    np.reconcile()
    ha.set(KITCHEN, "idle", friendly_name="Kitchen Speaker")
    assert np.players() == {"ha.kitchen_speaker": "Kitchen Speaker"}


# ---- the hub ----------------------------------------------------------------------------------


class StubAppleTv:
    def __init__(self) -> None:
        self.states = {"living-room": NpState(status="connected", play_state="playing", title="Severance")}
        self.listeners: list = []

    def snapshot(self):
        return dict(self.states)

    def state(self, device_id):
        return self.states.get(device_id)

    def artwork(self, device_id):
        return "atv-art"

    def name(self, device_id):
        return "Living Room"

    def add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)


async def test_the_hub_routes_both_kinds_of_key_and_merges_snapshots(env):
    ha, _, np, _, _, _ = env
    atv = StubAppleTv()
    hub = NowPlayingHub(atv, np)
    ha.set(KITCHEN, "playing", **PLAYING)
    assert hub.state("living-room").title == "Severance" and hub.name("living-room") == "Living Room"
    assert hub.artwork("living-room") == "atv-art"
    assert hub.state(KITCHEN).title == "Tidewater" and hub.name(KITCHEN) == "Kitchen Speaker"
    assert set(hub.snapshot()) == {"living-room", KITCHEN}
    seen: list[str] = []
    remove = hub.add_listener(seen.append)
    atv.listeners[0]("living-room")
    ha.set(KITCHEN, "paused", **PLAYING)
    assert seen == ["living-room", KITCHEN]
    remove()
    assert atv.listeners == []
