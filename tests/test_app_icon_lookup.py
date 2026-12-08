"""App icons from the iTunes Search API: request shape, response checks, caps and the on-disk cache."""

from __future__ import annotations

import asyncio
import io
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from PIL import Image

from director.app_icons.fetch import FetchFailed, http_fetch
from director.app_icons.lookup import (
    HIT_TTL_S,
    MAX_ENTRIES,
    MAX_IMAGE_BYTES,
    MAX_JSON_BYTES,
    MISS_TTL_S,
    ItunesLookup,
)
from tests.fakes import FakeClock

T0 = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
BUNDLE = "com.example.player"
ART = "https://is1-ssl.mzstatic.com/image/thumb/Purple/v4/ab/cd/icon/512x512bb.jpg"
LOOKUP = "https://itunes.apple.com/lookup?bundleId=com.example.player&country=us"


def jpeg(size: tuple[int, int] = (512, 512), color: tuple[int, int, int] = (40, 60, 160)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


def found(url: str = ART, bundle: str = BUNDLE) -> bytes:
    return json.dumps({"resultCount": 1, "results": [{"bundleId": bundle, "artworkUrl512": url}]}).encode()


class FakeFetch:
    """url -> body or exception; records each call's url and byte cap."""

    def __init__(self, routes: dict[str, bytes | Exception]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, int]] = []

    async def __call__(self, url: str, limit: int) -> bytes:
        self.calls.append((url, limit))
        body = self.routes.get(url, FetchFailed("HTTP 404"))
        if isinstance(body, Exception):
            raise body
        if len(body) > limit:
            raise FetchFailed("too large")
        return body


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(T0)


def lookup(tmp_path: Path, fetch: FakeFetch, clock: FakeClock, country: str = "us") -> ItunesLookup:
    return ItunesLookup(fetch, clock, tmp_path / "itunes", lambda: country)


async def test_a_hit_is_fetched_resized_to_512_and_cached_on_disk(tmp_path, clock):
    fetch = FakeFetch({LOOKUP: found(), ART: jpeg((600, 600))})
    icons = lookup(tmp_path, fetch, clock)
    assert icons.needs_fetch(BUNDLE)
    await icons.fetch(BUNDLE)
    assert fetch.calls == [(LOOKUP, MAX_JSON_BYTES), (ART, MAX_IMAGE_BYTES)]
    image = icons.icon(BUNDLE)
    assert image is not None and image.size == (512, 512) and image.mode == "RGB"
    png = tmp_path / "itunes/us/com.example.player.png"
    assert png.read_bytes().startswith(b"\x89PNG")
    assert not icons.needs_fetch(BUNDLE)
    assert not [p for p in png.parent.iterdir() if p.suffix == ".tmp"]


async def test_a_landscape_tvos_icon_is_centre_cropped_to_a_square(tmp_path, clock):
    # tvOS-only apps resolve without an entity parameter, but their artworkUrl512 is the 5:3 tvOS icon
    out = io.BytesIO()
    landscape = Image.new("RGB", (512, 307), (200, 30, 30))
    landscape.paste((30, 200, 30), (102, 0, 410, 307))  # the centre square, green; red sides outside it
    landscape.save(out, "JPEG", quality=95)
    icons = lookup(tmp_path, FakeFetch({LOOKUP: found(), ART: out.getvalue()}), clock)
    await icons.fetch(BUNDLE)
    image = icons.icon(BUNDLE)
    assert image.size == (512, 512)
    r, g, _ = image.getpixel((20, 256))
    assert g > 150 and r < 80  # the left edge is the green middle, not the red side


async def test_hits_live_thirty_days(tmp_path, clock):
    icons = lookup(tmp_path, FakeFetch({LOOKUP: found(), ART: jpeg()}), clock)
    await icons.fetch(BUNDLE)
    await clock.advance(HIT_TTL_S - 1)
    assert not icons.needs_fetch(BUNDLE)
    await clock.advance(2)
    assert icons.needs_fetch(BUNDLE)
    assert icons.icon(BUNDLE) is not None  # a stale icon still shows while it refreshes
    assert HIT_TTL_S == 30 * 24 * 3600


@pytest.mark.parametrize("routes", [
    {LOOKUP: json.dumps({"resultCount": 0, "results": []}).encode()},  # not in the store
    {},  # HTTP error
    {LOOKUP: b"not json"},
    {LOOKUP: found(), ART: b"not an image"},
])
async def test_misses_and_errors_are_cached_for_a_day(tmp_path, clock, routes):
    fetch = FakeFetch(routes)
    icons = lookup(tmp_path, fetch, clock)
    await icons.fetch(BUNDLE)
    assert icons.icon(BUNDLE) is None
    assert not icons.needs_fetch(BUNDLE)
    await clock.advance(MISS_TTL_S + 1)
    assert icons.needs_fetch(BUNDLE)
    assert MISS_TTL_S == 24 * 3600


async def test_a_failed_refresh_keeps_the_old_icon(tmp_path, clock):
    fetch = FakeFetch({LOOKUP: found(), ART: jpeg()})
    icons = lookup(tmp_path, fetch, clock)
    await icons.fetch(BUNDLE)
    await clock.advance(HIT_TTL_S + 1)
    fetch.routes.clear()
    await icons.fetch(BUNDLE)
    assert icons.icon(BUNDLE) is not None and not icons.needs_fetch(BUNDLE)


@pytest.mark.parametrize("url", [
    "http://is1-ssl.mzstatic.com/icon.jpg",  # not https
    "https://mzstatic.com.example.org/icon.jpg",  # not under mzstatic.com
    "https://evilmzstatic.com/icon.jpg",
    "https://user@is1-ssl.mzstatic.com/icon.jpg",
    "https://is1-ssl.mzstatic.com:8443/icon.jpg",
    "https://10.0.0.1/icon.jpg",
    "file:///etc/passwd",
    "https://is1-ssl.mzstatic.com/" + "a" * 4096,
    "",
])
async def test_artwork_outside_https_mzstatic_is_never_fetched(tmp_path, clock, url):
    fetch = FakeFetch({LOOKUP: found(url), url: jpeg()})
    icons = lookup(tmp_path, fetch, clock)
    await icons.fetch(BUNDLE)
    assert [u for u, _ in fetch.calls] == [LOOKUP]
    assert icons.icon(BUNDLE) is None and not icons.needs_fetch(BUNDLE)


async def test_deeply_nested_json_is_an_error_not_a_crash(tmp_path, clock):
    icons = lookup(tmp_path, FakeFetch({LOOKUP: b"[" * 200_000}), clock)
    await icons.fetch(BUNDLE)
    assert icons.icon(BUNDLE) is None and not icons.needs_fetch(BUNDLE)


@pytest.mark.parametrize("body", [
    json.dumps({"resultCount": 1, "results": [{"bundleId": BUNDLE, "artworkUrl512": 7}]}).encode(),
    json.dumps({"resultCount": 1, "results": "nope"}).encode(),
    json.dumps([1, 2]).encode(),
    json.dumps({"resultCount": 1, "results": [{"bundleId": "com.example.other", "artworkUrl512": ART}]}).encode(),
])
async def test_malformed_or_mismatched_results_are_misses(tmp_path, clock, body):
    fetch = FakeFetch({LOOKUP: body, ART: jpeg()})
    icons = lookup(tmp_path, fetch, clock)
    await icons.fetch(BUNDLE)
    assert [u for u, _ in fetch.calls] == [LOOKUP] and icons.icon(BUNDLE) is None


async def test_a_bundle_id_with_odd_characters_is_url_encoded_and_a_bad_one_never_leaves(tmp_path, clock):
    fetch = FakeFetch({})
    icons = lookup(tmp_path, fetch, clock)
    await icons.fetch("com.example.a_b-c")
    assert fetch.calls[0][0] == "https://itunes.apple.com/lookup?bundleId=com.example.a_b-c&country=us"
    for bad in ("../../etc/passwd", "com.example/x", "a&country=xx", "", ".hidden", "a" * 300):
        assert icons.needs_fetch(bad) is False and icons.icon(bad) is None
        await icons.fetch(bad)
    assert len(fetch.calls) == 1
    assert sorted(p.name for p in (tmp_path / "itunes/us").iterdir()) == ["com.example.a_b-c.json"]


async def test_the_country_is_part_of_the_request_and_the_cache(tmp_path, clock):
    country = ["us"]
    fetch = FakeFetch({LOOKUP: found(), ART: jpeg(),
                       LOOKUP.replace("country=us", "country=gb"): found(), })
    icons = ItunesLookup(fetch, clock, tmp_path / "itunes", lambda: country[0])
    await icons.fetch(BUNDLE)
    country[0] = "gb"
    assert icons.needs_fetch(BUNDLE) and icons.icon(BUNDLE) is None
    await icons.fetch(BUNDLE)
    assert (tmp_path / "itunes/gb/com.example.player.png").exists()


async def test_an_invalid_country_never_leaves_the_process(tmp_path, clock):
    fetch = FakeFetch({})
    icons = lookup(tmp_path, fetch, clock, country="../x")
    await icons.fetch(BUNDLE)
    assert fetch.calls == [] and icons.icon(BUNDLE) is None and not icons.needs_fetch(BUNDLE)


async def test_a_hanging_fetch_times_out_as_an_error(tmp_path, clock):
    async def hang(url: str, limit: int) -> bytes:
        await asyncio.Event().wait()
        return b""

    icons = ItunesLookup(hang, clock, tmp_path / "itunes", lambda: "us", timeout_s=0.01)
    await asyncio.wait_for(icons.fetch(BUNDLE), 5)
    assert icons.icon(BUNDLE) is None and not icons.needs_fetch(BUNDLE)


async def test_an_image_over_the_pixel_cap_is_refused(tmp_path, clock):
    out = io.BytesIO()
    Image.new("L", (8000, 6000)).save(out, "PNG")  # 48 MP of zeros: tiny on the wire
    fetch = FakeFetch({LOOKUP: found(ART.replace(".jpg", ".png")), ART.replace(".jpg", ".png"): out.getvalue()})
    icons = lookup(tmp_path, fetch, clock)
    await icons.fetch(BUNDLE)
    assert icons.icon(BUNDLE) is None


async def test_formats_other_than_png_and_jpeg_are_refused(tmp_path, clock):
    out = io.BytesIO()
    Image.new("RGB", (512, 512), (200, 10, 10)).save(out, "GIF")
    fetch = FakeFetch({LOOKUP: found(), ART: out.getvalue()})
    icons = lookup(tmp_path, fetch, clock)
    await icons.fetch(BUNDLE)
    assert icons.icon(BUNDLE) is None


async def test_the_cache_keeps_at_most_max_entries_oldest_out_first(tmp_path, clock):
    fetch = FakeFetch({LOOKUP: found(), ART: jpeg()})
    icons = ItunesLookup(fetch, clock, tmp_path / "itunes", lambda: "us", max_entries=3)
    for bundle in ("com.example.app0", BUNDLE, "com.example.app1", "com.example.app2"):
        await icons.fetch(bundle)
        await clock.advance(1)
    names = sorted(p.name for p in (tmp_path / "itunes/us").iterdir())
    assert names == ["com.example.app1.json", "com.example.app2.json", "com.example.player.json",
                     "com.example.player.png"]
    assert MAX_ENTRIES >= 100  # every app five Apple TVs can list as recent


async def test_a_corrupt_record_is_refetched(tmp_path, clock):
    icons = lookup(tmp_path, FakeFetch({LOOKUP: found(), ART: jpeg()}), clock)
    await icons.fetch(BUNDLE)
    (tmp_path / "itunes/us/com.example.player.json").write_text("{nope")
    assert icons.needs_fetch(BUNDLE)


async def test_logs_never_carry_the_image_bytes(tmp_path, clock, caplog):
    fetch = FakeFetch({LOOKUP: found(), ART: b"SENTINEL-BYTES" + b"\0" * 64})
    with caplog.at_level(logging.DEBUG):
        await lookup(tmp_path, fetch, clock).fetch(BUNDLE)
    assert "SENTINEL" not in caplog.text


# ---- the real fetch, against a loopback server ---------------------------------------------------

@pytest.fixture
async def icon_server(aiohttp_server):
    seen: list[dict[str, str]] = []

    async def ok(request: web.Request) -> web.Response:
        seen.append(dict(request.headers))
        return web.Response(body=b"x" * 100)

    async def big(_request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse()
        await resp.prepare(_request)
        try:
            for _ in range(8):
                await resp.write(b"x" * 64 * 1024)
            await resp.write_eof()
        except (ConnectionResetError, RuntimeError):
            pass
        return resp

    async def redirect(_request: web.Request) -> web.Response:
        raise web.HTTPFound("/ok")

    app = web.Application()
    app.router.add_get("/ok", ok)
    app.router.add_get("/big", big)
    app.router.add_get("/redirect", redirect)
    return await aiohttp_server(app), seen


async def test_the_real_fetch_reads_under_its_cap_with_a_generic_user_agent(icon_server):
    server, seen = icon_server
    async with aiohttp.ClientSession() as session:
        assert await http_fetch(session, "1.2.3")(str(server.make_url("/ok")), 1000) == b"x" * 100
    assert seen[0]["User-Agent"] == "HomeViewDirector/1.2.3"
    assert not {"From", "Referer", "Cookie", "Authorization"} & set(seen[0])


async def test_the_real_fetch_refuses_a_body_over_its_cap(icon_server):
    server, _ = icon_server
    async with aiohttp.ClientSession() as session:
        with pytest.raises(FetchFailed, match="too large"):
            await http_fetch(session, "1.2.3")(str(server.make_url("/big")), 256 * 1024)


async def test_the_real_fetch_never_follows_a_redirect(icon_server):
    server, seen = icon_server
    async with aiohttp.ClientSession() as session:
        with pytest.raises(FetchFailed, match="HTTP 302"):
            await http_fetch(session, "1.2.3")(str(server.make_url("/redirect")), 1000)
    assert seen == []


async def test_decoding_and_cache_writes_run_off_the_event_loop(tmp_path, clock, monkeypatch):
    import threading

    import director.app_icons.lookup as lookup_module

    threads: list[str] = []
    real_png, real_write = lookup_module.to_square_png, lookup_module.atomic_write_bytes

    def to_png(image):
        threads.append("decode:" + threading.current_thread().name)
        return real_png(image)

    def write(path, data):
        threads.append("write:" + threading.current_thread().name)
        return real_write(path, data)

    monkeypatch.setattr(lookup_module, "to_square_png", to_png)
    monkeypatch.setattr(lookup_module, "atomic_write_bytes", write)
    icons = lookup(tmp_path, FakeFetch({LOOKUP: found(), ART: jpeg()}), clock)
    await icons.fetch(BUNDLE)
    main = threading.main_thread().name
    assert icons.icon(BUNDLE) is not None
    assert [t.split(":")[0] for t in threads] == ["decode", "write", "write"]  # the PNG, then its record
    assert not [t for t in threads if t.endswith(":" + main)]
