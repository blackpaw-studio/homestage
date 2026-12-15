"""NowPlayingFeed: the latest frame of one Apple TV's Now Playing card, kept current while it plays.

It renders at once on start, so the remuxer has a frame before ffmpeg starts: the idle or
waiting card at worst, never an error for a down or missing device. Then it renders again when
the service says that device's card changed (a new item, a pause, artwork arriving), just after
each displayed second while something plays (the bar and times move), and just after each minute
turns in every state (the clock). Changes coalesce to at most one render per encoded frame.
A render failure is kept and raised to the consumer from `frame_bytes()`, as CardFeed does.

As in CardFeed, the drawing runs on the render pool through this feed's lane; the service's state, artwork and
device name are read on the loop (`np_inputs`), because the service's artwork cache is not thread-safe.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import Protocol

from PIL import Image

from director.card.feed import MIN_RENDER_INTERVAL_S, MINUTE_MARGIN_S, to_next_minute, wait_dirty
from director.card.header.watch import BURST_INTERVAL_S, HEADER_INTERVAL_S, HeaderWatch
from director.card.np_layout import APP_FALLBACK, shows_media
from director.card.np_render import IconSource, icon_image
from director.card.render import RenderResult
from director.card.render_pool import RenderLane, RenderPool, RenderRefused, inline_pool
from director.clock import Clock
from director.now_playing_state import NpState

_LOGGER = logging.getLogger(__name__)


class NpRenderer(Protocol):
    def render(self, state: NpState, now: datetime, *, artwork: Image.Image | None,
               device: str, icon: Image.Image | None = None) -> RenderResult: ...


class NowPlayingLive(Protocol):
    """The Now Playing service, as a card sees it."""

    def state(self, device_id: str) -> NpState | None: ...

    def artwork(self, device_id: str) -> Image.Image | None: ...

    def name(self, device_id: str) -> str | None: ...

    def add_listener(self, listener: Callable[[str], None]) -> Callable[[], None]: ...


@dataclass(frozen=True)
class NpFeedDeps:
    renderer: NpRenderer
    live: NowPlayingLive
    clock: Clock
    pool: RenderPool = field(default_factory=inline_pool, compare=False)
    icons: IconSource | None = None  # loop-only: read in np_inputs, never on a render thread


def to_next_second(state: NpState, now: datetime) -> float:
    """Seconds until just after the playing position next shows a new whole second."""
    if state.position is None or state.updated_at is None:
        return 1 + MINUTE_MARGIN_S
    position = state.position + max(0.0, (now - state.updated_at).total_seconds())
    return math.floor(position) + 1 - position + MINUTE_MARGIN_S


@dataclass(frozen=True)
class NpInputs:
    """What one Now Playing frame draws, read from the service on the loop."""

    state: NpState
    now: datetime
    artwork: Image.Image | None
    device: str
    icon: Image.Image | None = None


def np_inputs(deps: NpFeedDeps, device_id: str) -> NpInputs:
    """The service's current state for `device_id`; a missing device waits. Runs on the loop: the artwork cache
    and the icon resolver (which may queue a fetch) are loop-only. The icon is looked up only while an item is
    on screen, as the renderer draws it."""
    live = deps.live
    state = live.state(device_id) or NpState()
    icon = icon_image(deps.icons, state.app_id) if shows_media(state) else None
    return NpInputs(state, deps.clock.now(), live.artwork(device_id), live.name(device_id) or APP_FALLBACK, icon)


def draw_np(renderer: NpRenderer, inputs: NpInputs) -> RenderResult:
    """One frame from `inputs`. Safe on a render thread."""
    return renderer.render(inputs.state, inputs.now, artwork=inputs.artwork, device=inputs.device, icon=inputs.icon)


class NowPlayingFeed:
    def __init__(self, device_id: str, deps: NpFeedDeps) -> None:
        self._device_id = device_id
        self._deps = deps
        self._lane = RenderLane(deps.pool)
        self._dirty = asyncio.Event()
        self._frame: bytes | None = None
        self._error: BaseException | None = None
        self._animating = False
        self._rendered_at = 0.0
        self._loop_task: asyncio.Task | None = None
        self._remove_listener: Callable[[], None] | None = None
        self._full = False  # something other than the header changed: the next frame is a full render
        self._header_dirty = False
        self._header_urgent = False  # the change in hand starts a transition: it waits for nothing
        self._burst = False  # the header is mid-transition: its next step is due at the burst rate
        self._header_at = 0.0  # when the header was last painted (by a render or a repaint)
        self._header = HeaderWatch(deps.renderer, deps.clock, self._on_header)

    def frame_bytes(self) -> bytes:
        """The latest frame as raw RGB bytes; raises the render error if the last render failed."""
        if self._error is not None:
            raise self._error
        if self._frame is None:
            raise RuntimeError("the Now Playing feed has not started")
        return self._frame

    async def start(self) -> None:
        """Render the first frame now (raising if that fails), then keep it current."""
        await self._render()
        if self._error is not None:
            raise self._error
        self._remove_listener = self._deps.live.add_listener(self._on_change)
        self._header.start()
        self._loop_task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._header.stop()
        if self._remove_listener is not None:
            self._remove_listener()
            self._remove_listener = None
        task, self._loop_task = self._loop_task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._lane.close()  # the job in flight finishes; its frame is never published

    def _on_change(self, device_id: str) -> None:
        if device_id == self._device_id:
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
            await wait_dirty(self._dirty, clock, self._next_tick())
            timed = not self._dirty.is_set()  # a timer woke us: the clock or the playing position
            _, wait = self._plan(clock.monotonic(), timed)
            if wait > 0:
                await clock.sleep(wait)  # changes in the meantime fold into this one frame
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
        job = self._header.repaint_job()
        try:
            result = None if job is None else await self._lane.run("header_repaint", job)
        except RenderRefused:
            raise
        except Exception as exc:  # fall back to a full render, which keeps and reports its own failure
            _LOGGER.warning("now playing header repaint failed: feed=np card=%s: %s", self._device_id,
                            type(exc).__name__)
            result = None
        if result is None:
            await self._render()
            return
        self._header_at = self._deps.clock.monotonic()
        self._frame = result.image.tobytes()
        self._error = None
        self._keep_moving()

    def _next_tick(self) -> float:
        now = self._deps.clock.now()
        minute = to_next_minute(now)
        if not self._animating:
            return minute
        state = self._deps.live.state(self._device_id) or NpState()
        return min(minute, to_next_second(state, now))

    async def _render(self) -> None:
        self._full = False  # whatever made the frame stale is about to be drawn
        self._rendered_at = self._header_at = self._deps.clock.monotonic()
        self._header.sync()
        job = partial(draw_np, self._deps.renderer, np_inputs(self._deps, self._device_id))
        try:
            result = await self._lane.run("np", job)
        except RenderRefused:
            raise
        except Exception as exc:  # the feeder turns this into the session's failure
            _LOGGER.error("now playing render failed: feed=np card=%s: %s", self._device_id, type(exc).__name__)
            self._error = exc
            return
        self._frame = result.image.tobytes()
        self._error = None
        self._animating = result.animating
        self._keep_moving()
