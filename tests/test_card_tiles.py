"""TileCache: bounded on-disk tiles, blank on failure, per-template directories, no key leaks."""

import asyncio
import io
import logging
from datetime import datetime, timezone

import aiohttp
import pytest
from aiohttp import web
from PIL import Image

from director.card.tiles import MAX_TILE_BYTES, TileCache, TileFetchFailed, http_fetch
from tests.fakes import FakeClock

T0 = datetime(2026, 12, 6, 19, 0, tzinfo=timezone.utc)
TEMPLATE = "https://{s}.tiles.example/{z}/{x}/{y}.png?key={key}"
OTHER = "https://other.example/{z}/{x}/{y}.png"
KEY = "SENTINEL-TILE-KEY-7f3e"


def png(color=(10, 20, 30), size=(256, 256)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


class FakeFetch:
    def __init__(self) -> None:
        self.urls: list[str] = []
        self.fail = False
        self.body = png()

    async def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        if self.fail:
            raise TileFetchFailed(f"HTTP 500 for {url}")
        return self.body


def cache_at(tmp_path, fetch, clock, **kw) -> TileCache:
    return TileCache(tmp_path / "tiles", fetch, clock, **kw)


async def test_a_fetched_tile_is_decoded_cached_and_not_fetched_again(tmp_path):
    fetch, clock = FakeFetch(), FakeClock(T0)
    cache = cache_at(tmp_path, fetch, clock)
    tile = await cache.get(TEMPLATE, 3, 4, 4, KEY)
    assert tile.size == (256, 256) and tile.getpixel((0, 0))[:3] == (10, 20, 30)
    assert fetch.urls == ["https://a.tiles.example/3/4/4.png?key=SENTINEL-TILE-KEY-7f3e"]
    assert (await cache.get(TEMPLATE, 3, 4, 4, KEY)).size == (256, 256)
    assert cache.cached(TEMPLATE, 3, 4, 4, KEY) is not None
    assert len(fetch.urls) == 1


async def test_tiles_survive_a_restart_on_disk(tmp_path):
    fetch, clock = FakeFetch(), FakeClock(T0)
    await cache_at(tmp_path, fetch, clock).get(TEMPLATE, 3, 4, 4, KEY)
    again = cache_at(tmp_path, fetch, clock)
    assert again.cached(TEMPLATE, 3, 4, 4, KEY) is not None
    assert len(fetch.urls) == 1


async def test_a_tile_fetched_with_one_key_is_not_reused_for_another(tmp_path):
    """A placeholder tile served for a wrong key must not survive the key being fixed."""
    fetch, clock = FakeFetch(), FakeClock(T0)
    cache = cache_at(tmp_path, fetch, clock)
    fetch.body = png(color=(128, 128, 128))  # the provider's "API KEY REQUIRED" tile
    await cache.get(TEMPLATE, 3, 4, 4, "WRONG-KEY")
    fetch.body = png(color=(10, 20, 30))
    fixed = await cache.get(TEMPLATE, 3, 4, 4, KEY)
    assert fixed.getpixel((0, 0))[:3] == (10, 20, 30)
    assert len(fetch.urls) == 2
    assert cache.cached(TEMPLATE, 3, 4, 4, KEY).getpixel((0, 0))[:3] == (10, 20, 30)


async def test_no_key_ever_appears_in_a_cache_path(tmp_path):
    fetch, clock = FakeFetch(), FakeClock(T0)
    cache = cache_at(tmp_path, fetch, clock)
    await cache.get(TEMPLATE, 3, 4, 4, KEY)
    await cache.get(TEMPLATE, 3, 4, 4, "ANOTHER-KEY")
    paths = [str(p.relative_to(tmp_path)) for p in (tmp_path / "tiles").rglob("*") if p.is_file()]
    assert len(paths) == 2
    assert all(KEY not in p and "ANOTHER-KEY" not in p for p in paths)


async def test_a_keyless_template_shares_tiles_whatever_key_is_set(tmp_path):
    fetch, clock = FakeFetch(), FakeClock(T0)
    cache = cache_at(tmp_path, fetch, clock)
    await cache.get(OTHER, 3, 4, 4, None)
    await cache.get(OTHER, 3, 4, 4, "SOME-KEY")
    assert len(fetch.urls) == 1


async def test_templates_are_kept_apart(tmp_path):
    fetch, clock = FakeFetch(), FakeClock(T0)
    cache = cache_at(tmp_path, fetch, clock)
    await cache.get(TEMPLATE, 3, 4, 4, KEY)
    fetch.body = png(color=(200, 0, 0))
    other = await cache.get(OTHER, 3, 4, 4, None)
    assert other.getpixel((0, 0))[:3] == (200, 0, 0)
    assert cache.cached(TEMPLATE, 3, 4, 4, KEY).getpixel((0, 0))[:3] == (10, 20, 30)
    assert len({p.parent.parent.parent for p in (tmp_path / "tiles").rglob("*.png")}) == 2


async def test_a_failure_gives_a_blank_tile_that_is_not_written_or_refetched_within_a_minute(tmp_path):
    fetch, clock = FakeFetch(), FakeClock(T0)
    fetch.fail = True
    cache = cache_at(tmp_path, fetch, clock)
    assert await cache.get(TEMPLATE, 3, 4, 4, KEY) is None
    assert not list((tmp_path / "tiles").rglob("*.png"))
    fetch.fail = False
    await clock.advance(59)
    assert await cache.get(TEMPLATE, 3, 4, 4, KEY) is None
    assert len(fetch.urls) == 1
    await clock.advance(1)
    assert await cache.get(TEMPLATE, 3, 4, 4, KEY) is not None
    assert len(fetch.urls) == 2


async def test_undecodable_bytes_are_a_failure(tmp_path):
    fetch, clock = FakeFetch(), FakeClock(T0)
    fetch.body = b"<html>rate limited</html>"
    cache = cache_at(tmp_path, fetch, clock)
    assert await cache.get(TEMPLATE, 3, 4, 4, KEY) is None
    assert not list((tmp_path / "tiles").rglob("*.png"))


async def test_a_failure_log_never_contains_the_key(tmp_path, caplog):
    fetch, clock = FakeFetch(), FakeClock(T0)
    fetch.fail = True
    with caplog.at_level(logging.DEBUG):
        await cache_at(tmp_path, fetch, clock).get(TEMPLATE, 3, 4, 4, KEY)
    assert caplog.text and KEY not in caplog.text


async def test_eviction_keeps_the_total_under_the_cap_and_drops_least_recently_used_first(tmp_path):
    fetch, clock = FakeFetch(), FakeClock(T0)
    size = len(fetch.body)
    cache = cache_at(tmp_path, fetch, clock, max_bytes=3 * size, memory_tiles=0)
    for x in range(3):
        await cache.get(OTHER, 5, x, 0, None)
    assert cache.cached(OTHER, 5, 0, 0, None) is not None  # touch tile 0: tile 1 is now the oldest
    await cache.get(OTHER, 5, 3, 0, None)
    on_disk = sum(p.stat().st_size for p in (tmp_path / "tiles").rglob("*.png"))
    assert on_disk <= 3 * size
    assert cache.cached(OTHER, 5, 1, 0, None) is None
    assert all(cache.cached(OTHER, 5, x, 0, None) is not None for x in (0, 2, 3))


async def test_eviction_order_persists_across_a_restart(tmp_path):
    fetch, clock = FakeFetch(), FakeClock(T0)
    size = len(fetch.body)
    cache = cache_at(tmp_path, fetch, clock, max_bytes=2 * size, memory_tiles=0)
    await cache.get(OTHER, 5, 0, 0, None)
    await clock.advance(10)
    await cache.get(OTHER, 5, 1, 0, None)
    await clock.advance(10)
    cache.cached(OTHER, 5, 0, 0, None)  # tile 0 is now the most recent
    await clock.advance(10)
    again = cache_at(tmp_path, fetch, clock, max_bytes=2 * size, memory_tiles=0)
    await again.get(OTHER, 5, 2, 0, None)
    assert again.cached(OTHER, 5, 1, 0, None) is None and again.cached(OTHER, 5, 0, 0, None) is not None


async def test_concurrent_requests_for_one_tile_fetch_once(tmp_path):
    fetch, clock = FakeFetch(), FakeClock(T0)
    cache = cache_at(tmp_path, fetch, clock)
    tiles = await asyncio.gather(*(cache.get(TEMPLATE, 3, 4, 4, KEY) for _ in range(5)))
    assert all(t is not None for t in tiles) and len(fetch.urls) == 1


# ---- the real fetch ----------------------------------------------------------------------------

@pytest.fixture
async def tile_server(aiohttp_server):
    seen: list[dict[str, str]] = []

    async def tile(request: web.Request) -> web.StreamResponse:
        seen.append(dict(request.headers))
        z = request.match_info["z"]
        if z == "9":
            return web.Response(status=403, text="no")
        if z == "8":  # chunked, no Content-Length, over the cap
            body = b"\x89PNG" + bytes(MAX_TILE_BYTES + 10)
            resp = web.StreamResponse(headers={"Content-Type": "image/png"})
            resp.enable_chunked_encoding()
            await resp.prepare(request)
            try:
                for i in range(0, len(body), 256 * 1024):
                    await resp.write(body[i:i + 256 * 1024])
                await resp.write_eof()
            except (ConnectionResetError, RuntimeError):
                pass  # the client hung up once it passed the cap: the point of the test
            return resp
        return web.Response(body=png(), content_type="image/png")

    app = web.Application()
    app.router.add_get("/{z}/{x}/{y}.png", tile)
    server = await aiohttp_server(app)
    return server, seen


async def test_the_real_fetch_sends_a_generic_user_agent_and_nothing_identifying(tile_server):
    server, seen = tile_server
    async with aiohttp.ClientSession() as session:
        body = await http_fetch(session, "1.2.3")(str(server.make_url("/3/4/5.png")))
    assert body.startswith(b"\x89PNG")
    (headers,) = seen
    assert headers["User-Agent"] == "HomeViewDirector/1.2.3"
    assert not {"From", "Referer", "Cookie", "Authorization"} & set(headers)


async def test_the_real_fetch_raises_tile_fetch_failed_on_an_error_status(tile_server):
    server, _ = tile_server
    async with aiohttp.ClientSession() as session:
        with pytest.raises(TileFetchFailed):
            await http_fetch(session, "1.2.3")(str(server.make_url("/9/4/5.png")))


class _Protocol:
    """Flow control is irrelevant here: the reader never pauses a transport."""

    connected = True

    def pause_reading(self) -> None:
        pass

    def resume_reading(self) -> None:
        pass


class _PiecewiseSession:
    """An aiohttp session stand-in whose body arrives in pieces: only the first is buffered when reading starts."""

    def __init__(self, pieces: list[bytes]) -> None:
        self.pieces = pieces

    def get(self, url, **kwargs):
        session = self

        class _Response:
            status = 200

            async def __aenter__(self):
                loop = asyncio.get_running_loop()
                self.content = aiohttp.StreamReader(_Protocol(), 2 ** 16, loop=loop)
                self.content.feed_data(session.pieces[0])
                self._feeder = asyncio.create_task(self._feed_rest())
                return self

            async def _feed_rest(self):
                for piece in session.pieces[1:]:
                    await asyncio.sleep(0)
                    self.content.feed_data(piece)
                self.content.feed_eof()

            async def __aexit__(self, *exc):
                self._feeder.cancel()

        return _Response()


async def test_the_real_fetch_reads_a_fragmented_response_to_the_end():
    body = png()
    pieces = [body[i:i + 100] for i in range(0, len(body), 100)]
    assert len(pieces) > 1
    assert await http_fetch(_PiecewiseSession(pieces), "1.2.3")("https://t.example/1/2/3.png") == body


async def test_the_real_fetch_refuses_an_oversized_fragmented_response():
    pieces = [bytes(256 * 1024)] * 5
    with pytest.raises(TileFetchFailed, match="too large"):
        await http_fetch(_PiecewiseSession(pieces), "1.2.3")("https://t.example/1/2/3.png")


async def test_the_real_fetch_refuses_an_oversized_chunked_response(tile_server):
    server, _ = tile_server
    async with aiohttp.ClientSession() as session:
        with pytest.raises(TileFetchFailed, match="too large"):
            await http_fetch(session, "1.2.3")(str(server.make_url("/8/4/5.png")))


# ---- tiles for the delivery camera ------------------------------------------------

from director.card.camera import (  # noqa: E402
    FRAME,
    LEVEL_HYSTERESIS,
    Camera,
    ease,
    project,
    target_camera,
    tile_level,
    tiles_for_camera,
    wanted_tiles,
)

DHOME = (41.0, -122.4)  # the mockup's synthetic home
NORTH_M_PER_DEG = 111_195.0
# One view at most needs ceil(1088 / 256) + 1 = 6 tiles a side; an approach crosses ≤ 6 levels.
VIEW_TILES_MAX = 36
LEVELS_MAX = 6


def test_the_tile_level_is_floor_plus_one_and_holds_until_well_below_the_boundary():
    assert tile_level(12.0, None) == 13
    assert tile_level(12.99, None) == 13
    assert tile_level(13.0, 13) == 14  # zooming in switches at the boundary (never upscales)
    assert tile_level(12.0 - LEVEL_HYSTERESIS + 0.01, 13) == 13  # zooming out holds the finer level
    assert tile_level(12.0 - LEVEL_HYSTERESIS - 0.01, 13) == 12


def test_tiles_cover_the_frame_at_256_times_two_to_the_frac():
    cam = target_camera("nearby", [DHOME, (DHOME[0] + 900 / NORTH_M_PER_DEG, DHOME[1])])
    level = tile_level(cam.zoom, None)
    tiles = tiles_for_camera(cam, level)
    size = 256 * 2 ** (cam.zoom - (level - 1))
    assert all(t.size == pytest.approx(size) for t in tiles)
    assert min(t.left for t in tiles) <= 0 and min(t.top for t in tiles) <= 0
    assert max(t.left + t.size for t in tiles) >= FRAME and max(t.top + t.size for t in tiles) >= FRAME
    assert len(tiles) == len({(t.z, t.x, t.y) for t in tiles}) <= VIEW_TILES_MAX


def test_a_tile_sits_where_the_camera_projects_its_corner():
    cam = Camera(14.3, 150.75, 192.4)
    level = tile_level(cam.zoom, None)
    for t in tiles_for_camera(cam, level)[:3]:
        n = 2 ** t.z
        import math
        lon = t.x / n * 360 - 180
        lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * t.y / n))))
        x, y = project(cam, (lat, lon))
        assert (x, y) == pytest.approx((t.left, t.top), abs=1e-6)


def approach() -> list[set[tuple[int, int, int]]]:
    """A courier driving 3.6 km to the door, a GPS fix every 5 s, frames at 2 fps."""
    fetched, cam, level, frames = set(), None, None, []
    for i in range(0, 3600 // 10 + 1):  # 10 m per 5 s fix
        metres = 3600 - i * 10
        courier = (DHOME[0] + metres / NORTH_M_PER_DEG, DHOME[1])
        phase = "at_door" if metres <= 150 else "nearby" if metres <= 1000 else "on_the_way"
        target = target_camera(phase, [DHOME, courier])
        for _ in range(10):
            cam = ease(cam, target, 0.5)
            level = tile_level(cam.zoom, level)
            frames.append(set(wanted_tiles(cam, target, level)))
    return frames


def test_an_approach_fetches_a_bounded_number_of_distinct_tiles():
    distinct = set().union(*approach())
    assert len(distinct) <= VIEW_TILES_MAX * LEVELS_MAX


def test_zoom_oscillating_within_a_level_never_changes_the_level():
    level, seen = None, set()
    for z in (14.05, 13.95, 13.9, 14.1, 13.88, 14.02) * 5:
        level = tile_level(z, level)
        seen.add(level)
    assert len(seen) == 1


def test_the_wanted_tiles_include_the_target_view_so_they_prefetch_while_easing():
    far = target_camera("on_the_way", [DHOME, (DHOME[0] + 3600 / NORTH_M_PER_DEG, DHOME[1])])
    close = target_camera("at_door", [DHOME, (DHOME[0] + 100 / NORTH_M_PER_DEG, DHOME[1])])
    level = tile_level(far.zoom, None)
    wanted = set(wanted_tiles(far, close, level))
    target_level = tile_level(close.zoom, None)
    assert {(t.z, t.x, t.y) for t in tiles_for_camera(close, target_level)} <= wanted
    assert {(t.z, t.x, t.y) for t in tiles_for_camera(far, level)} <= wanted


WARM = [(x, y) for x in range(3) for y in range(2)]
STRESS_OPS = 2000  # per reader thread: enough interleavings to hit the unlocked LRU races, still well under a second


def tile_color(x: int, y: int) -> tuple[int, int, int]:
    return 40 * x + 1, 40 * y + 2, 99


class ColorFetch:
    """Serves each tile in its own colour, decided by its x and y."""

    async def __call__(self, url: str) -> bytes:
        *_, x, y = url.removesuffix(".png").split("/")
        return png(tile_color(int(x), int(y)), size=(8, 8))


async def test_cached_from_threads_while_storing(tmp_path):
    import sys
    import threading

    cache = TileCache(tmp_path / "tiles", ColorFetch(), FakeClock(T0), memory_tiles=2)
    for x, y in WARM:
        assert await cache.get(OTHER, 5, x, y, None) is not None
    errors: list[BaseException] = []
    wrong: list[tuple[int, int, tuple]] = []

    def read() -> None:
        try:
            for i in range(STRESS_OPS):
                x, y = WARM[i % len(WARM)]
                hit = cache.cached(OTHER, 5, x, y, None)
                if hit is not None and hit.getpixel((0, 0))[:3] != tile_color(x, y):
                    wrong.append((x, y, hit.getpixel((0, 0))))
        except BaseException as exc:  # noqa: BLE001 - the assertion below reports it
            errors.append(exc)

    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        readers = [threading.Thread(target=read) for _ in range(2)]
        for t in readers:
            t.start()
        for n in range(STRESS_OPS // 10):
            await cache.get(OTHER, 6, n, 0, None)
            cache.cached(OTHER, 5, *WARM[n % len(WARM)], None)
        for t in readers:
            t.join()
    finally:
        sys.setswitchinterval(old)
    assert errors == [] and wrong == []
