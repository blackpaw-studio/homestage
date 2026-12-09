"""The icon resolver: uploads beat the lookup, render-time reads never await, and fetches run one at a time."""

from __future__ import annotations

import asyncio
import io
from datetime import datetime, timezone

import pytest
from PIL import Image

from director.app_icons.resolver import MAX_PENDING, MEMORY_ICONS, RECHECK_S, IconResolver
from director.app_icons.uploads import IconUploads
from tests.fakes import FakeClock, settle

T0 = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
A, B, C = "com.example.alpha", "com.example.beta", "com.example.gamma"


def png(color: tuple[int, int, int]) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (128, 128), color).save(out, "PNG")
    return out.getvalue()


class FakeLookup:
    """In-memory stand-in for ItunesLookup: icons per (country, bundle), fetches gated by a test."""

    def __init__(self) -> None:
        self.country_code = "us"
        self.icons: dict[tuple[str, str], Image.Image] = {}
        self.due: set[tuple[str, str]] = set()
        self.fetched: list[tuple[str, str]] = []
        self.active = 0
        self.max_active = 0
        self.gate: asyncio.Event | None = None
        self.remote: dict[str, Image.Image] = {}
        self.fail: set[str] = set()

    def country(self) -> str:
        return self.country_code

    def icon(self, bundle_id: str) -> Image.Image | None:
        return self.icons.get((self.country_code, bundle_id))

    def cached(self, bundle_id: str) -> bool:
        return (self.country_code, bundle_id) in self.icons

    def png(self, bundle_id: str) -> bytes | None:
        return b"itunes-png" if self.cached(bundle_id) else None

    def needs_fetch(self, bundle_id: str) -> bool:
        return (self.country_code, bundle_id) in self.due

    async def fetch(self, bundle_id: str) -> None:
        key = (self.country_code, bundle_id)  # as ItunesLookup: the storefront is read when the fetch starts
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if self.gate is not None:
                await self.gate.wait()
            if bundle_id in self.fail:
                raise RuntimeError("boom")
            self.fetched.append(key)
            self.due.discard(key)
            if bundle_id in self.remote:
                self.icons[key] = self.remote[bundle_id]
        finally:
            self.active -= 1


class Spawner:
    def __init__(self) -> None:
        self.tasks: list[asyncio.Task] = []

    def __call__(self, coro) -> None:
        self.tasks.append(asyncio.ensure_future(coro))

    async def drain(self) -> None:
        await asyncio.wait_for(asyncio.gather(*self.tasks), 5)


@pytest.fixture
def parts(tmp_path):
    known: list[str] = []
    lookup, spawn, clock = FakeLookup(), Spawner(), FakeClock(T0)
    uploads = IconUploads(tmp_path / "uploads")
    resolver = IconResolver(uploads, lookup, spawn, clock, known_apps=lambda: list(known))
    return resolver, lookup, spawn, clock, uploads, known


async def test_an_upload_beats_the_lookup(parts):
    resolver, lookup, _, _, uploads, _ = parts
    lookup.icons[("us", A)] = Image.new("RGB", (512, 512), (0, 0, 255))
    assert resolver.icon_for(A).getpixel((5, 5)) == (0, 0, 255)
    await resolver.upload(A, png((255, 0, 0)))
    assert resolver.icon_for(A).getpixel((5, 5)) == (255, 0, 0)
    assert resolver.source(A) == "upload" and resolver.png(A) == uploads.png(A)
    assert resolver.remove(A) is True
    assert resolver.icon_for(A).getpixel((5, 5)) == (0, 0, 255) and resolver.source(A) == "itunes"


async def test_a_miss_is_none_at_once_and_prefetches_once(parts):
    resolver, lookup, spawn, _, _, _ = parts
    lookup.due.add(("us", A))
    lookup.remote[A] = Image.new("RGB", (512, 512), (9, 9, 9))
    lookup.gate = asyncio.Event()
    assert resolver.icon_for(A) is None
    assert resolver.icon_for(A) is None  # memory: no second disk read, no second fetch
    await settle()
    lookup.gate.set()
    await spawn.drain()
    assert lookup.fetched == [("us", A)] and len(spawn.tasks) == 1
    assert resolver.icon_for(A).getpixel((0, 0)) == (9, 9, 9)  # the finished fetch refreshed memory


async def test_prefetches_run_one_at_a_time_and_deduplicate(parts):
    resolver, lookup, spawn, _, _, _ = parts
    lookup.due |= {("us", A), ("us", B), ("us", C)}
    lookup.gate = asyncio.Event()
    resolver.prefetch([A, B, A, C, B])
    resolver.prefetch([C])
    await settle()
    assert lookup.max_active == 1
    lookup.gate.set()
    await spawn.drain()
    assert lookup.fetched == [("us", A), ("us", B), ("us", C)] and lookup.max_active == 1


async def test_nothing_due_fetches_nothing_and_an_upload_skips_the_lookup(parts):
    resolver, lookup, spawn, _, _, _ = parts
    await resolver.upload(B, png((1, 2, 3)))
    lookup.due.add(("us", B))
    resolver.prefetch([A, B, "../bad", None, ""])
    await spawn.drain()
    assert lookup.fetched == []


async def test_a_failing_fetch_does_not_stop_the_queue(parts):
    resolver, lookup, spawn, _, _, _ = parts
    lookup.due |= {("us", A), ("us", B)}
    lookup.fail.add(A)
    resolver.prefetch([A, B])
    await spawn.drain()
    assert lookup.fetched == [("us", B)]
    lookup.due.add(("us", C))
    resolver.prefetch([C])  # a new worker starts after the last one finished
    await spawn.drain()
    assert lookup.fetched[-1] == ("us", C)


async def test_start_prefetches_the_known_apps(parts):
    resolver, lookup, spawn, _, _, known = parts
    known += [A, B]
    lookup.due |= {("us", A), ("us", B)}
    resolver.start()
    await spawn.drain()
    assert lookup.fetched == [("us", A), ("us", B)]


async def test_a_storefront_change_refetches_the_known_apps_and_drops_memory(parts):
    resolver, lookup, spawn, _, _, known = parts
    known.append(A)
    lookup.icons[("us", A)] = Image.new("RGB", (512, 512), (1, 1, 1))
    assert resolver.icon_for(A) is not None
    resolver.settings_saved()  # same storefront: nothing to do
    assert spawn.tasks == []
    lookup.country_code = "gb"
    lookup.due.add(("gb", A))
    resolver.settings_saved()
    await spawn.drain()
    assert lookup.fetched == [("gb", A)]
    assert resolver.icon_for(A) is None  # no gb icon: the us one is not shown


async def test_memory_is_rechecked_after_a_while(parts):
    resolver, lookup, _, clock, _, _ = parts
    assert resolver.icon_for(A) is None
    lookup.icons[("us", A)] = Image.new("RGB", (512, 512), (4, 4, 4))  # written by another path
    await clock.advance(RECHECK_S - 1)
    assert resolver.icon_for(A) is None
    await clock.advance(2)
    assert resolver.icon_for(A) is not None


async def test_memory_and_the_queue_are_bounded(parts):
    resolver, lookup, spawn, _, _, _ = parts
    for i in range(MEMORY_ICONS + 5):
        lookup.icons[("us", f"com.example.app{i}")] = Image.new("RGB", (512, 512))
        resolver.icon_for(f"com.example.app{i}")
    assert resolver.memory_size() == MEMORY_ICONS
    lookup.gate = asyncio.Event()
    many = [f"com.example.q{i}" for i in range(MAX_PENDING + 50)]
    lookup.due |= {("us", b) for b in many}
    resolver.prefetch(many)
    assert resolver.pending() <= MAX_PENDING
    lookup.gate.set()
    await spawn.drain()


async def test_icon_for_rejects_bad_bundle_ids_without_touching_anything(parts):
    resolver, lookup, spawn, _, _, _ = parts
    for bad in (None, "", "../x", "a/b"):
        assert resolver.icon_for(bad) is None
    assert spawn.tasks == [] and resolver.memory_size() == 0


async def test_a_storefront_change_during_a_lookup_still_fetches_the_new_storefront(parts):
    resolver, lookup, spawn, _, _, known = parts
    known.append(A)
    lookup.due.add(("us", A))
    lookup.gate = asyncio.Event()
    resolver.prefetch([A])
    await settle()  # the us lookup is in flight
    lookup.country_code = "gb"
    lookup.due.add(("gb", A))
    resolver.settings_saved()
    lookup.gate.set()
    await spawn.drain()
    assert ("gb", A) in lookup.fetched


async def test_an_upload_is_decoded_and_written_off_the_event_loop(parts, monkeypatch):
    import threading

    import director.app_icons.resolver as resolver_module

    resolver, _, _, _, uploads, _ = parts
    threads: list[str] = []
    real_process, real_store = resolver_module.process_upload, uploads.store

    def process(data):
        threads.append(threading.current_thread().name)
        return real_process(data)

    def store(bundle_id, icon):
        threads.append(threading.current_thread().name)
        return real_store(bundle_id, icon)

    monkeypatch.setattr(resolver_module, "process_upload", process)
    monkeypatch.setattr(uploads, "store", store)
    await resolver.upload(A, png((5, 6, 7)))
    main = threading.main_thread().name
    assert len(threads) == 2 and main not in threads
    assert resolver.icon_for(A).getpixel((5, 5)) == (5, 6, 7)


async def test_a_synthetic_ha_player_key_is_upload_only_and_never_looked_up(parts):
    resolver, lookup, spawn, _, _, known = parts
    key = "ha.kitchen_speaker"
    lookup.due.add(("us", key))
    known.append(key)
    assert resolver.icon_for(key) is None
    resolver.prefetch([key])
    resolver.start()
    await settle()
    assert spawn.tasks == [] and lookup.fetched == []
    await resolver.upload(key, png((0, 200, 0)))
    assert resolver.icon_for(key).getpixel((5, 5)) == (0, 200, 0) and resolver.source(key) == "upload"
