"""CardFeed: the latest frame of one card, kept current while the card plays.

It renders at once on start (missing tiles blank, no picture yet), then fetches what the
frame lacked in the background and renders again as each tile or the picture arrives. It
also renders when a referenced entity's state or attributes change, when HA connects or
drops (the waiting layout), at least every REFRESH_S so relative times stay current, and
just after each minute turns so the header clock is never a minute behind. While a
delivery card's camera eases or its phase crossfades (the render says `animating`), it
renders every frame, passing the last `motion` back, and stops once everything settles.
A render failure is kept and raised to the consumer from `frame_bytes()`.

The Pillow work runs on the render pool, through this feed's lane. Everything else (the header's bookkeeping, the
tile lookup's inputs, the camera still, publishing the frame and what follows a render) stays on the loop. The feed's
one loop task is its serial lane: a change that arrives while a render is in flight folds into the next frame.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import Any, Protocol

from PIL import Image

from director.card import CARD_FPS
from director.card.camera_poll import CAMERA_REFRESH_S, CameraPoll
from director.card.header.watch import BURST_INTERVAL_S, HEADER_INTERVAL_S, HeaderWatch
from director.card.render import HaView, RenderResult
from director.card.render_pool import RenderLane, RenderPool, RenderRefused, inline_pool
from director.clock import Clock
from director.map_tiles import MapTiles
from director.rules import CardSource, is_camera_entity
from director.settings import card_entities

_LOGGER = logging.getLogger(__name__)

REFRESH_S = 30.0
# The card shows a clock, so it also re-renders just after each minute turns. The margin keeps a
# timer that fires a hair early (monotonic vs wall time) from rendering the old minute again.
MINUTE_MARGIN_S = 0.05
# At most one render per encoded frame: a chatty sensor coalesces instead of spending
# 60–170 ms of Pillow work for every update.
MIN_RENDER_INTERVAL_S = 1.0 / CARD_FPS


class Renderer(Protocol):
    def render(self, card: Any, ha: HaView, now: Any, *, image: Image.Image | None,
               tile: Callable[[int, int, int], Image.Image | None], map_tiles: MapTiles,
               api_key: str | None, motion: Any = None, image_at: datetime | None = None) -> RenderResult: ...


class ListenableHa(HaView, Protocol):
    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]: ...


class Tiles(Protocol):
    def cached(self, template: str, z: int, x: int, y: int, api_key: str | None) -> Image.Image | None: ...

    def get(self, template: str, z: int, x: int, y: int,
            api_key: str | None) -> Awaitable[Image.Image | None]: ...


class Images(Protocol):
    def get(self, entity_id: str, state_key: str) -> Awaitable[Image.Image | None]: ...


class Camera(Protocol):
    def snapshot(self, entity_id: str) -> Awaitable[Image.Image | None]: ...


@dataclass(frozen=True)
class FeedDeps:
    renderer: Renderer
    ha: ListenableHa
    images: Images | None
    tiles: Tiles | None
    clock: Clock
    map_tiles: MapTiles
    api_key: str | None
    camera: Camera | None = None
    pool: RenderPool = field(default_factory=inline_pool, compare=False)


class CardFeed:
    def __init__(self, source: CardSource, deps: FeedDeps) -> None:
        self._card = source.card
        self._source_id = source.id
        self._deps = deps
        self._lane = RenderLane(deps.pool)
        self._entities = card_entities(source.card)
        self._dirty = asyncio.Event()
        self._frame: bytes | None = None
        self._error: BaseException | None = None
        self._seen: object = None
        self._image: Image.Image | None = None
        self._image_key: str | None = None
        self._poll = self._camera_poll(source)
        self._wanted_tiles: set[tuple[int, int, int]] = set()
        self._tasks: set[asyncio.Task] = set()
        self._loop_task: asyncio.Task | None = None
        self._remove_listener: Callable[[], None] | None = None
        self._rendered_at = 0.0
        self._motion: Any = None  # the last render's, so the next one eases and fades from it
        self._full = False  # something other than the header changed: the next frame is a full render
        self._header_dirty = False
        self._header_urgent = False  # the change in hand starts a transition: it waits for nothing
        self._burst = False  # the header is mid-transition: its next step is due at the burst rate
        self._header_at = 0.0  # when the header was last painted (by a render or a repaint)
        self._header = HeaderWatch(deps.renderer, deps.clock, self._on_header)

    # ---- consumer side --------------------------------------------------------------------------

    def frame_bytes(self) -> bytes:
        """The latest frame as raw RGB bytes; raises the render error if the last render failed."""
        if self._error is not None:
            raise self._error
        if self._frame is None:
            raise RuntimeError("the card feed has not started")
        return self._frame

    async def start(self) -> None:
        """Render the first frame now (raising if that fails), then keep it current."""
        self._seen = self._snapshot()
        await self._render()
        if self._error is not None:
            raise self._error
        self._remove_listener = self._deps.ha.add_listener(self._on_ha)
        self._header.start()
        self._loop_task = asyncio.create_task(self._loop())
        if self._poll is not None:
            self._spawn(self._poll_camera(self._poll))

    async def stop(self) -> None:
        self._header.stop()
        if self._remove_listener is not None:
            self._remove_listener()
            self._remove_listener = None
        tasks = [t for t in (self._loop_task, *self._tasks) if t is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._loop_task = None
        self._tasks.clear()
        await self._lane.close()  # the job in flight finishes; its frame is never published

    # ---- triggers -------------------------------------------------------------------------------

    def _snapshot(self) -> object:
        ha = self._deps.ha
        return ha.connected, ha.home, tuple(ha.entity(e) for e in self._entities)

    def _on_ha(self) -> None:
        seen = self._snapshot()
        if seen != self._seen:
            self._seen = seen
            self._mark()

    def _mark(self) -> None:
        """Something other than the header changed: render the whole frame."""
        self._full = True
        self._dirty.set()

    def _on_header(self, urgent: bool) -> None:
        """An activity changed (or the list was edited): only the header needs painting."""
        self._header_dirty = True
        self._header_urgent = self._header_urgent or urgent
        self._dirty.set()

    async def _loop(self) -> None:
        try:
            await self._run()
        except RenderRefused:  # shutting down: keep the last frame
            pass

    async def _run(self) -> None:
        clock = self._deps.clock
        while True:
            await self._wait_dirty(min(REFRESH_S, to_next_minute(clock.now())))
            timed = not self._dirty.is_set()  # a timer woke us: the clock or a stale value, so a full render
            _, wait = self._plan(clock.monotonic(), timed)
            if wait > 0:
                await clock.sleep(wait)  # events in the meantime fold into this one frame
            header_only, _ = self._plan(clock.monotonic(), timed)
            self._dirty.clear()
            self._header_dirty = self._header_urgent = False
            if header_only:
                await self._repaint()  # a full render still pending stays pending
                if self._full:
                    self._dirty.set()
            else:
                await self._render()

    def _plan(self, mono: float, timed: bool) -> tuple[bool, float]:
        """(whether the next frame is a header-only repaint, how long to hold off for it). A render keeps the frame
        rate. A repaint keeps its own pace: 1 Hz for a change within an activity, the burst rate for a transition
        (its start included). A transition is never held back by a full render that is pending but not yet due:
        the header repaints at the burst rate meanwhile and the render stays pending."""
        render_wait = self._rendered_at + MIN_RENDER_INTERVAL_S - mono
        if timed or not self._header_dirty:
            return False, render_wait
        moving = self._header_urgent or self._burst
        header_wait = self._header_at + (BURST_INTERVAL_S if moving else HEADER_INTERVAL_S) - mono
        if not self._full or (moving and render_wait > header_wait):
            return True, header_wait
        return False, render_wait

    def _keep_moving(self) -> None:
        """While the header is mid-transition, the next frame is its next step: repaint it at the burst rate."""
        self._burst = self._header.animating()
        if self._burst:
            self._header_dirty = True
            self._dirty.set()

    async def _repaint(self) -> None:
        if self._error is not None:  # the last render failed: repainting would serve an old frame over it
            await self._render()
            return
        deps = self._deps
        job = self._header.repaint_job()
        try:
            result = None if job is None else await self._lane.run("header_repaint", job)
        except RenderRefused:
            raise
        except Exception as exc:  # fall back to a full render, which keeps and reports its own failure
            _LOGGER.warning("header repaint failed: feed=card card=%s: %s", self._source_id, type(exc).__name__)
            result = None
        if result is None:
            await self._render()
            return
        self._header_at = deps.clock.monotonic()
        self._frame = result.image.tobytes()
        self._error = None
        self._keep_moving()

    async def _wait_dirty(self, timeout: float) -> None:
        await wait_dirty(self._dirty, self._deps.clock, timeout)

    def _camera_poll(self, source: CardSource) -> CameraPoll | None:
        camera, entity_id = self._deps.camera, source.card.image_entity
        if camera is None or entity_id is None or not is_camera_entity(entity_id):
            return None
        return CameraPoll(lambda: camera.snapshot(entity_id), self._deps.clock)

    async def _poll_camera(self, poll: CameraPoll) -> None:
        """A still every CAMERA_REFRESH_S from the start of the last fetch. One fetch at a time:
        the next starts only when this one is done."""
        clock = self._deps.clock
        while True:
            started = clock.monotonic()
            if await poll.tick():
                self._mark()
            await clock.sleep(CAMERA_REFRESH_S - (clock.monotonic() - started))

    # ---- rendering ------------------------------------------------------------------------------

    async def _render(self) -> None:
        """One full frame: inputs gathered here on the loop, drawn on the render pool, published back here."""
        self._full = False  # whatever made the frame stale is about to be drawn
        deps = self._deps
        self._rendered_at = self._header_at = deps.clock.monotonic()
        self._header.sync()
        template = deps.map_tiles.url_template
        tiles = deps.tiles
        key = deps.api_key
        lookup = (lambda z, x, y: tiles.cached(template, z, x, y, key)) if tiles is not None else (lambda z, x, y: None)
        snap = None if self._poll is None else self._poll.current
        job = partial(deps.renderer.render, self._card, deps.ha, deps.clock.now(),
                      image=self._image if snap is None else snap.image, tile=lookup,
                      map_tiles=deps.map_tiles, api_key=deps.api_key, motion=self._motion,
                      image_at=None if snap is None else snap.at)
        try:
            result = await self._lane.run("delivery" if self._card.layout == "delivery" else "card", job)
        except RenderRefused:
            raise
        except Exception as exc:  # the feeder turns this into the session's failure
            _LOGGER.error("card render failed: feed=card card=%s: %s", self._source_id, type(exc).__name__)
            self._error = exc
            return
        self._frame = result.image.tobytes()
        self._error = None
        self._motion = result.motion
        if result.animating:
            self._mark()  # the next frame moves on its own: render it at the frame rate
        self._keep_moving()
        self._fetch_missing(result.missing_tiles)
        self._fetch_image()

    def _fetch_missing(self, missing: tuple[tuple[int, int, int], ...]) -> None:
        tiles = self._deps.tiles
        if tiles is None:
            return
        for ref in missing:
            if ref not in self._wanted_tiles:
                self._wanted_tiles.add(ref)
                self._spawn(self._fetch_tile(tiles, ref))

    async def _fetch_tile(self, tiles: Tiles, ref: tuple[int, int, int]) -> None:
        try:
            image = await tiles.get(self._deps.map_tiles.url_template, *ref, self._deps.api_key)
        finally:
            self._wanted_tiles.discard(ref)
        if image is not None:
            self._mark()

    def _fetch_image(self) -> None:
        images, entity_id = self._deps.images, self._card.image_entity
        if is_camera_entity(entity_id):
            return  # a camera's still comes from the poll, not from its state changing
        entity = self._deps.ha.entity(entity_id) if entity_id else None
        if images is None or entity is None or entity.state == self._image_key:
            return
        self._image_key = entity.state
        self._spawn(self._load_image(images, entity_id, entity.state))

    async def _load_image(self, images: Images, entity_id: str, state_key: str) -> None:
        """Fetch the picture; a miss or an error is asked for again on the next render
        (HaImages' own negative cache keeps that from hammering HA)."""
        try:
            image = await images.get(entity_id, state_key)
        except Exception:
            self._forget_image_key(state_key)
            raise
        if state_key != self._image_key:
            return  # a newer state's fetch owns the picture
        if image is None:
            self._image_key = None
        if image is not self._image:
            self._image = image
            self._mark()

    def _forget_image_key(self, state_key: str) -> None:
        if self._image_key == state_key:
            self._image_key = None

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            _LOGGER.warning("card fetch failed: %s", type(task.exception()).__name__)


def to_next_minute(now: datetime) -> float:
    """Seconds until just after the minute turns."""
    return 60 - now.second - now.microsecond / 1e6 + MINUTE_MARGIN_S


async def wait_dirty(dirty: asyncio.Event, clock: Clock, timeout: float) -> None:
    """Until `dirty` is set or `timeout` passes on the clock, whichever comes first."""
    woken = asyncio.create_task(dirty.wait())
    timer = asyncio.create_task(clock.sleep(timeout))
    try:
        await asyncio.wait({woken, timer}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (woken, timer):
            task.cancel()
        await asyncio.gather(woken, timer, return_exceptions=True)
