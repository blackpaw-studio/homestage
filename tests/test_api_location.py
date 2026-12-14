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
    install_location(app, fake_ha, Upstream())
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


# ---- GET /api/geocode ------------------------------------------------------------------

import json  # noqa: E402

from director.app_icons.fetch import FetchFailed  # noqa: E402
from director.http_get import Reply  # noqa: E402

UPSTREAM = json.dumps({"results": [
    {"name": "Springfield", "latitude": 41.1, "longitude": -122.5, "timezone": "America/Los_Angeles",
     "admin1": "Exampleland", "country": "Testia"}]}).encode()


class Upstream:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.urls = reply or Reply(200, UPSTREAM), error, []

    async def __call__(self, url):
        self.urls.append(url)
        if self.error:
            raise self.error
        return self.reply


async def geocode_client(aiohttp_client, upstream):
    app = build_api_app(_Control(), allowed_hosts=[HOST])
    install_location(app, ha(), upstream)
    return await aiohttp_client(app, headers={"Host": HOST})


async def test_geocode_returns_the_mapped_places(aiohttp_client):
    upstream = Upstream()
    client = await geocode_client(aiohttp_client, upstream)
    resp = await client.get("/api/geocode", params={"q": "Springfield"})
    assert resp.status == 200
    assert (await resp.json())["results"] == [{"name": "Springfield", "admin": "Exampleland", "country": "Testia",
                                               "lat": 41.1, "lon": -122.5, "tz": "America/Los_Angeles"}]
    assert len(upstream.urls) == 1 and "name=Springfield" in upstream.urls[0]


@pytest.mark.parametrize("params", [{}, {"q": ""}, {"q": "   "}])
async def test_geocode_needs_a_query(aiohttp_client, params):
    upstream = Upstream()
    client = await geocode_client(aiohttp_client, upstream)
    resp = await client.get("/api/geocode", params=params)
    assert resp.status == 400 and (await resp.json())["error"] == "query_required"
    assert upstream.urls == []


async def test_geocode_caps_the_query_at_100_characters(aiohttp_client):
    upstream = Upstream()
    client = await geocode_client(aiohttp_client, upstream)
    assert (await client.get("/api/geocode", params={"q": "a" * 100})).status == 200
    resp = await client.get("/api/geocode", params={"q": "a" * 101})
    assert resp.status == 400 and (await resp.json())["error"] == "query_too_long"
    assert len(upstream.urls) == 1


@pytest.mark.parametrize("upstream", [Upstream(Reply(503, b"down")), Upstream(error=FetchFailed("ClientError")),
                                      Upstream(Reply(200, b"<html>"))])
async def test_an_upstream_failure_is_a_502_with_a_message(aiohttp_client, upstream):
    client = await geocode_client(aiohttp_client, upstream)
    resp = await client.get("/api/geocode", params={"q": "x"})
    body = await resp.json()
    assert resp.status == 502 and body["error"] == "geocode_failed" and body["message"]
    assert "<html>" not in body["message"]
