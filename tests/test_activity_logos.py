"""Team logos from Home Assistant: untrusted URLs, fetched off the render path, cached, and never fatal."""

from __future__ import annotations

import asyncio
import io
from datetime import datetime, timezone

import aiohttp
import pytest
from aiohttp import web
from PIL import Image

from director.activities.logos import LOGO_MAX_BYTES, NEGATIVE_TTL_S, LogoStore, logo_fetch
from director.app_icons.fetch import FetchFailed
from tests.fakes import FakeClock

ESPN = "https://a.espncdn.com/i/teamlogos/nhl/500/har.png"
OTHER = "https://a.espncdn.com/i/teamlogos/nhl/500/sum.png"


def png(size: tuple[int, int] = (40, 30), colour=(10, 120, 200, 255)) -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", size, colour).save(out, "PNG")
    return out.getvalue()


class FakeFetch:
    def __init__(self, *replies) -> None:
        self.replies = list(replies)  # bytes, or an exception to raise; the last one repeats
        self.calls: list[tuple[str, int]] = []
        self.gate: asyncio.Event | None = None

    async def __call__(self, url: str, limit: int) -> bytes:
        self.calls.append((url, limit))
        if self.gate is not None:
            await self.gate.wait()
        reply = self.replies[min(len(self.calls), len(self.replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply


class Rig:
    def __init__(self, fetch, hosts=("a.espncdn.com",), **kw) -> None:
        self.clock = FakeClock(datetime(2026, 12, 10, tzinfo=timezone.utc))
        self.tasks: list[asyncio.Future] = []
        self.ready = 0
        self.store = LogoStore(fetch, hosts, self.clock, lambda coro: self.tasks.append(asyncio.ensure_future(coro)),
                               on_ready=self._on_ready, **kw)

    def _on_ready(self) -> None:
        self.ready += 1

    async def settle(self) -> None:
        await asyncio.gather(*self.tasks)
        self.tasks.clear()


async def test_a_logo_is_fetched_off_the_render_path_then_served_from_the_cache() -> None:
    fetch = FakeFetch(png())
    rig = Rig(fetch)
    assert rig.store.get(ESPN) is None and fetch.calls == []  # asking never waits; the fetch is only scheduled
    await rig.settle()
    got = rig.store.get(ESPN)
    assert got is not None and got.mode == "RGBA" and rig.ready == 1 and rig.store.version == 1
    assert rig.store.get(ESPN) is got and len(fetch.calls) == 1
    assert fetch.calls[0][1] == LOGO_MAX_BYTES == 5 * 1024 * 1024


async def test_a_request_while_the_fetch_is_in_flight_does_not_start_another() -> None:
    fetch = FakeFetch(png())
    fetch.gate = asyncio.Event()
    rig = Rig(fetch)
    rig.store.get(ESPN)
    rig.store.get(ESPN)
    await asyncio.sleep(0)
    fetch.gate.set()
    await rig.settle()
    assert len(fetch.calls) == 1


async def test_a_failure_draws_nothing_and_is_not_retried_for_a_minute_then_a_success_shows() -> None:
    fetch = FakeFetch(FetchFailed("HTTP 500"), png())
    rig = Rig(fetch)
    rig.store.get(ESPN)
    await rig.settle()
    assert rig.store.get(ESPN) is None and rig.ready == 0 and rig.store.version == 0
    await rig.clock.advance(NEGATIVE_TTL_S - 1)
    assert rig.store.get(ESPN) is None and len(fetch.calls) == 1  # still inside the failure window
    await rig.clock.advance(2)
    assert rig.store.get(ESPN) is None  # asks again, off the render path
    await rig.settle()
    assert len(fetch.calls) == 2 and rig.store.get(ESPN) is not None and rig.ready == 1  # and the success tells the header to repaint


@pytest.mark.parametrize("url", [
    "http://a.espncdn.com/x.png",  # not https
    "https://evil.example/x.png",  # not on the list
    "https://a.espncdn.com.evil.example/x.png",  # a lookalike
    "https://user:pw@a.espncdn.com/x.png",  # credentials
    "https://a.espncdn.com:8443/x.png",  # another port
    "https://127.0.0.1/x.png",
    "file:///etc/passwd",
    "//a.espncdn.com/x.png",
    "",
])
async def test_a_url_off_the_allowlist_is_never_fetched(url) -> None:
    fetch = FakeFetch(png())
    rig = Rig(fetch)
    assert rig.store.get(url) is None
    await rig.settle()
    assert fetch.calls == [] and rig.tasks == []


async def test_hosts_match_case_insensitively_and_the_list_is_configurable() -> None:
    fetch = FakeFetch(png())
    rig = Rig(fetch, hosts=("Logos.Example.COM",))
    rig.store.get("https://logos.example.com/har.png")
    rig.store.get(ESPN)  # no longer on the list
    await rig.settle()
    assert [u for u, _ in fetch.calls] == ["https://logos.example.com/har.png"]


@pytest.mark.parametrize("body", [b"", b"not an image at all", b"\x89PNG\r\n\x1a\n" + b"\0" * 20, png()[:-30]])
async def test_bytes_that_do_not_decode_count_as_a_failure(body) -> None:
    rig = Rig(FakeFetch(body))
    rig.store.get(ESPN)
    await rig.settle()
    assert rig.store.get(ESPN) is None and rig.ready == 0


async def test_an_image_over_the_pixel_guard_is_refused_before_decoding() -> None:
    rig = Rig(FakeFetch(png((20, 20))), max_pixels=100)
    rig.store.get(ESPN)
    await rig.settle()
    assert rig.store.get(ESPN) is None
    ok = Rig(FakeFetch(png((10, 10))), max_pixels=100)
    ok.store.get(ESPN)
    await ok.settle()
    assert ok.store.get(ESPN) is not None


async def test_a_large_logo_is_kept_at_a_small_size() -> None:
    rig = Rig(FakeFetch(png((600, 300))))
    rig.store.get(ESPN)
    await rig.settle()
    got = rig.store.get(ESPN)
    assert max(got.size) <= 128 and got.width == 2 * got.height  # aspect kept


async def test_the_least_recently_used_logo_is_dropped_past_the_capacity() -> None:
    fetch = FakeFetch(png())
    rig = Rig(fetch, capacity=2)
    urls = [f"https://a.espncdn.com/{n}.png" for n in "abc"]
    for url in urls[:2]:
        rig.store.get(url)
    await rig.settle()
    assert rig.store.get(urls[0]) is not None  # a is now the most recently used
    rig.store.get(urls[2])
    await rig.settle()
    assert rig.store.get(urls[1]) is None  # b went
    assert rig.store.get(urls[0]) is not None and rig.store.get(urls[2]) is not None


async def test_a_fetch_that_hangs_is_cut_off_and_counts_as_a_failure() -> None:
    fetch = FakeFetch(png())
    fetch.gate = asyncio.Event()  # never set
    rig = Rig(fetch, timeout_s=0.01)
    rig.store.get(ESPN)
    await rig.settle()
    assert rig.store.get(ESPN) is None and rig.ready == 0


async def test_an_unexpected_error_in_the_fetch_never_escapes_the_store() -> None:
    rig = Rig(FakeFetch(RuntimeError("boom")))
    rig.store.get(ESPN)
    await rig.settle()  # gather would raise if the task did
    assert rig.store.get(ESPN) is None


# ---- the real fetch ------------------------------------------------------------------------------------

async def test_a_redirect_to_another_host_is_refused_and_that_host_is_never_contacted(aiohttp_server) -> None:
    hits: list[str] = []

    async def landing(request: web.Request) -> web.Response:
        hits.append(request.path)
        return web.Response(body=png(), content_type="image/png")

    elsewhere = web.Application()
    elsewhere.router.add_get("/logo.png", landing)
    target = await aiohttp_server(elsewhere)

    async def redirect(_request: web.Request) -> web.Response:
        raise web.HTTPFound(str(target.make_url("/logo.png")))

    origin = web.Application()
    origin.router.add_get("/logo.png", redirect)
    server = await aiohttp_server(origin)
    async with aiohttp.ClientSession() as session:
        with pytest.raises(FetchFailed, match="HTTP 302"):
            await logo_fetch(session, "1.2.3")(str(server.make_url("/logo.png")), LOGO_MAX_BYTES)
    assert hits == []
