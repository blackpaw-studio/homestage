"""The location API: GET /api/ha-home (HA's home) and GET /api/geocode (place search)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from director.api import build_api_app
from director.api_location import install_location

HOST = "127.0.0.1:8780"


class _Control:
    def status(self):
        return {}

    async def play_now(self, source_id=None, duration_min=None):
        pass

    async def stop(self):
        pass

    async def skip_today(self):
        pass


def ha(connected=True, home=(41.0, -122.4), tz="America/Los_Angeles"):
    return SimpleNamespace(connected=connected, home=home, home_time_zone=tz)


async def make_client(aiohttp_client, fake_ha):
    app = build_api_app(_Control(), allowed_hosts=[HOST])
    install_location(app, fake_ha)
    return await aiohttp_client(app, headers={"Host": HOST})


async def test_ha_home_gives_the_lat_lon_and_zone(aiohttp_client):
    client = await make_client(aiohttp_client, ha())
    resp = await client.get("/api/ha-home")
    assert resp.status == 200
    assert await resp.json() == {"lat": 41.0, "lon": -122.4, "tz": "America/Los_Angeles"}


async def test_ha_home_has_a_null_zone_when_ha_gives_none(aiohttp_client):
    client = await make_client(aiohttp_client, ha(tz=None))
    assert (await (await client.get("/api/ha-home")).json())["tz"] is None


@pytest.mark.parametrize("fake", [ha(connected=False), ha(home=None)])
async def test_ha_home_is_404_when_ha_is_not_connected_or_has_no_home(aiohttp_client, fake):
    client = await make_client(aiohttp_client, fake)
    resp = await client.get("/api/ha-home")
    assert resp.status == 404 and (await resp.json())["error"] == "no_home"
