"""GET /api/ha-players/{entity_id}: a configured HA player's live state and the apps seen on it."""

from __future__ import annotations

import pytest

from director.api import build_api_app
from director.api_ha_players import install_ha_players
from director.now_playing_state import NpState

HOST = "127.0.0.1:8780"
KITCHEN = "media_player.kitchen_speaker"


class _Control:
    def status(self):
        return {}

    async def play_now(self, source_id=None, duration_min=None):
        pass

    async def stop(self):
        pass

    async def skip_today(self):
        pass


class Players:
    def state(self, entity_id):
        if entity_id != KITCHEN:
            return None
        return NpState(status="connected", play_state="playing", app_id="ha.kitchen_speaker", app_name="Radio",
                       title="Tidewater", artist="The Harbor Lights",
                       artwork_hash=f"/api/media_player_proxy/{KITCHEN}?token=SECRET&cache=1")

    def name(self, entity_id):
        return "Kitchen Speaker"

    def apps(self, entity_id):
        if entity_id != KITCHEN:
            return None
        return [("com.spotify.client", "Spotify"), ("ha.kitchen_speaker", "Radio"), ("ha.kitchen_speaker", "")]


@pytest.fixture
async def client(aiohttp_client):
    app = build_api_app(_Control(), allowed_hosts=[HOST])
    install_ha_players(app, Players())
    return await aiohttp_client(app, headers={"Host": HOST})


async def test_a_configured_player_answers_its_state_and_apps(client):
    resp = await client.get(f"/api/ha-players/{KITCHEN}")
    assert resp.status == 200
    body = await resp.json()
    assert body == {"entity_id": KITCHEN, "name": "Kitchen Speaker", "status": "connected",
                    "play_state": "playing", "title": "Tidewater", "artist": "The Harbor Lights",
                    "app_id": "ha.kitchen_speaker", "app_name": "Radio",
                    "apps": [{"bundle_id": "com.spotify.client", "name": "Spotify"},
                             {"bundle_id": "Radio", "name": "Radio"}]}
    assert "token" not in await resp.text() and "media_player_proxy" not in await resp.text()


@pytest.mark.parametrize("bad", ["light.kitchen", "media_player.Kitchen", "media_player.a%2F..", "media_player.a%2e%2e"])
async def test_a_bad_id_is_400(client, bad):
    resp = await client.get(f"/api/ha-players/{bad}")
    assert resp.status == 400
    assert (await resp.json()) == {"error": "bad_entity_id"}


async def test_an_unconfigured_player_is_404(client):
    resp = await client.get("/api/ha-players/media_player.den_tv")
    assert resp.status == 404 and (await resp.json()) == {"error": "not_found"}
