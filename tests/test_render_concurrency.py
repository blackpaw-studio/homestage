"""Acceptance: two feeds and a stream of previews share one TileCache and the fonts across both render workers, and
every frame they draw is the frame the same scene draws inline on one thread."""

from __future__ import annotations

import asyncio
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from PIL import Image

from director.card.feed import MIN_RENDER_INTERVAL_S
from director.card.render import CardRenderer
from director.card.service import CardKit, with_header
from director.card.tiles import TileCache, TileFetchFailed
from director.config import RetryConfig
from director.rules import CardSource
from director.settings import EffectiveSettings
from tests.card_scenes import (D_COURIER, D_NOW, DELIVERY, DELIVERY_APP, DELIVERY_ENTITIES, HOME, TILES, TZ,
                               delivery_entities, ent, fake_tile)
from tests.fakes import FakeClock, settle
from tests.render_fakes import CountingPool, inline_counting_pool

SIZE = 360  # big enough that renders overlap on the two workers, small enough to keep the test quick
STEPS = 7
PREVIEWS_PER_STEP = 3  # 21 previews in all
INFO = CardSource(id="info", name="Info", kind="card", card=DELIVERY)
ORDER = CardSource(id="order", name="Order", kind="card", card=DELIVERY_APP)
START = D_NOW["otw"]


class Ha:
    """Both cards' entities; a change tells every feed, inline twins included."""

    connected = True
    home = HOME

    def __init__(self) -> None:
        self.data = {**DELIVERY_ENTITIES, **delivery_entities("out_for_delivery", D_COURIER["otw"])}
        self.listeners: list = []

    def entity(self, entity_id: str):
        return self.data.get(entity_id)

    def add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def change(self, updates: dict) -> None:
        self.data = {**self.data, **updates}
        for listener in list(self.listeners):
            listener()


class FrozenView:
    connected = True
    home = HOME

    def __init__(self, data: dict) -> None:
        self._data = data

    def entity(self, entity_id: str):
        return self._data.get(entity_id)


def png_tile(url: str) -> bytes:
    *_, z, x, y = url.removesuffix(".png").split("/")
    out = io.BytesIO()
    fake_tile(int(z), int(x), int(y)).save(out, "PNG")
    return out.getvalue()


class Fetch:
    """Serves tiles while warming up, then fails: a tile the warm-up missed stays blank for every feed alike,
    instead of reaching whichever renders after it lands."""

    def __init__(self) -> None:
        self.serving = True

    async def __call__(self, url: str) -> bytes:
        if not self.serving:
            raise TileFetchFailed("offline")
        return png_tile(url)


def kit(ha: Ha, clock: FakeClock, tiles: TileCache, pool) -> CardKit:
    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(INFO, ORDER), rules=(), map_tiles=TILES)
    return CardKit(renderer=with_header(CardRenderer(SIZE, TZ), TZ), ha=ha, images=None, tiles=tiles, clock=clock,
                   settings=lambda: settings, key_env=None, environ={}, pool=pool,
                   new_renderer=lambda: with_header(CardRenderer(SIZE, TZ), TZ))


async def warm(k: CardKit, tiles: TileCache) -> None:
    """Fetch every tile either card draws, so no frame waits on one (the map then never changes under a feed)."""
    for source_id in (INFO.id, ORDER.id):
        while missing := k.frame(source_id).missing_tiles:
            for ref in missing:
                await tiles.get(TILES.url_template, *ref, None)


async def drain(pool: CountingPool, done: list[int]) -> None:
    """Until every job submitted so far has finished and the loop has published what it drew."""
    while done[0] < len(pool.submitted):
        await pool.finished.get()
        done[0] += 1
        await settle()


def step_changes(i: int) -> dict:
    courier = D_COURIER["near"] if i % 2 else D_COURIER["otw"]
    return {"sensor.order_pin": ent(str(1000 + i)),
            **delivery_entities("arriving_soon" if i % 2 else "out_for_delivery", courier)}


async def test_two_feeds_and_previews_share_tiles_and_fonts(tmp_path) -> None:
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="render")
    clock, ha = FakeClock(START), Ha()
    fetch = Fetch()
    tiles = TileCache(tmp_path / "tiles", fetch, clock, memory_tiles=2)  # tiny: every lookup churns the LRU
    real, ref = CountingPool(executor), inline_counting_pool()
    live, inline = kit(ha, clock, tiles, real), kit(ha, clock, tiles, ref)
    await warm(inline, tiles)
    fetch.serving = False
    feeds = [live.feed(INFO.id), live.feed(ORDER.id)]
    twins = [inline.feed(INFO.id), inline.feed(ORDER.id)]
    done, previews = [0], []
    try:
        for feed in (*feeds, *twins):
            await feed.start()
        for i in range(STEPS):
            for n in range(PREVIEWS_PER_STEP):
                source_id = (INFO.id, ORDER.id)[(i + n) % 2]
                view = FrozenView(dict(ha.data))  # previews read their own copy: the next change can't reach them
                pending = asyncio.create_task(live.preview(source_id, view=view, now=clock.now()))
                previews.append((pending, await inline.preview(source_id, view=view, now=clock.now())))
            await settle()  # every preview has read the clock
            ha.change(step_changes(i))
            await clock.advance(MIN_RENDER_INTERVAL_S)
            await drain(real, done)
            for feed, twin in zip(feeds, twins):
                assert feed.frame_bytes() == twin.frame_bytes(), f"step {i}"
        for pending, expected in previews:
            assert (await pending).tobytes() == expected.tobytes()
        assert len(previews) == STEPS * PREVIEWS_PER_STEP
        assert {"card", "delivery", "preview"} <= set(real.submitted)
    finally:
        for feed in (*feeds, *twins):
            await feed.stop()
        executor.shutdown(wait=True, cancel_futures=True)
