"""Place search: Open-Meteo's geocoding reply mapped to the places the Settings page offers."""

from __future__ import annotations

import json

import aiohttp
import pytest
from aiohttp import web
from yarl import URL

from director.app_icons.fetch import FetchFailed
from director.geocode import MAX_PLACES, geocode_url, http_geocode_fetch, parse_places


def hit(name="Springfield", lat=41.1, lon=-122.5, tz="America/Los_Angeles", admin1="Exampleland", country="Testia"):
    return {"id": 1, "name": name, "latitude": lat, "longitude": lon, "timezone": tz, "admin1": admin1,
            "country": country, "elevation": 3.0}


def body(*results) -> bytes:
    return json.dumps({"results": list(results), "generationtime_ms": 0.4}).encode()


def test_a_hit_maps_to_name_admin_country_lat_lon_and_zone():
    (place,) = parse_places(body(hit()))
    assert place == {"name": "Springfield", "admin": "Exampleland", "country": "Testia",
                     "lat": 41.1, "lon": -122.5, "tz": "America/Los_Angeles"}


def test_a_missing_admin_area_or_country_is_null():
    (place,) = parse_places(body({"name": "Nowhere", "latitude": 1.0, "longitude": 2.0, "timezone": "UTC"}))
    assert place["admin"] is None and place["country"] is None


def test_results_are_capped_at_eight():
    assert len(parse_places(body(*[hit(name=f"P{i}") for i in range(12)]))) == MAX_PLACES == 8


def test_a_missing_results_key_is_no_places():
    assert parse_places(b'{"generationtime_ms": 0.2}') == []


@pytest.mark.parametrize("bad", [hit(lat=91), hit(lon=-181), hit(tz="Mars/Base"), hit(tz=None), hit(name=""),
                                 hit(lat="41"), hit(lat=True), {"name": "x"}, "nope"])
def test_a_hit_with_bad_bounds_zone_or_shape_is_dropped(bad):
    assert parse_places(body(bad, hit(name="Keeper"))) == [parse_places(body(hit(name="Keeper")))[0]]


@pytest.mark.parametrize("raw", [b"not json", b"[]", b'{"results": 5}'])
def test_a_reply_that_is_not_the_expected_shape_raises(raw):
    with pytest.raises(ValueError):
        parse_places(raw)


def test_the_url_carries_the_query_as_encoded_params_and_asks_for_eight():
    url = URL(geocode_url("St. John's & Co/#1"))
    assert url.host == "geocoding-api.open-meteo.com" and url.path == "/v1/search"
    assert url.query["name"] == "St. John's & Co/#1"  # round-trips: nothing leaked into the path or other params
    assert url.query["count"] == "8" and url.query["format"] == "json"


async def test_the_request_carries_a_project_user_agent_and_nothing_personal(aiohttp_server):
    seen: dict[str, str] = {}

    async def handler(request: web.Request) -> web.Response:
        seen.update(request.headers)
        return web.Response(body=body(hit()), content_type="application/json")

    app = web.Application()
    app.router.add_get("/v1/search", handler)
    server = await aiohttp_server(app)
    async with aiohttp.ClientSession() as session:
        reply = await http_geocode_fetch(session, "1.2.3")(str(server.make_url("/v1/search")) + "?name=x")
    assert reply.status == 200 and parse_places(reply.body)[0]["name"] == "Springfield"
    assert seen["User-Agent"] == "HomeStage/1.2.3 (+https://github.com/blackpaw-studio/homestage)"
    assert "@" not in seen["User-Agent"]


async def test_an_oversize_reply_fails(aiohttp_server):
    async def handler(request: web.Request) -> web.Response:
        return web.Response(body=b"x" * (3 * 1024 * 1024))

    app = web.Application()
    app.router.add_get("/v1/search", handler)
    server = await aiohttp_server(app)
    async with aiohttp.ClientSession() as session:
        with pytest.raises(FetchFailed):
            await http_geocode_fetch(session, "1")(str(server.make_url("/v1/search")))
