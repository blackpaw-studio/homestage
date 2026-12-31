"""CardKit: everything a card needs, resolved from the current settings at each use.

The remuxer asks it for a feed per activation (`feed`), and the snapshot endpoint for a
single frame (`frame`). The tile key is resolved here: the stored key, else the env var
the YAML names (`map_tiles.key_env`). Nothing else ever sees the environment.

Previews, replays and JPEG encodes run on the render pool (kind `preview`). The preview renderers are shared, so
`preview_lock` lets one preview render at a time; it is held only while a render runs, never across a fetch.
Every feed the kit builds runs on the same pool.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, tzinfo
from functools import partial
from typing import Any, TypeVar

from PIL import Image

from director.activities.alert_rotation import AlertRotation
from director.activities.board import ActivityBoard
from director.activities.rotation import CompactRotation
from director.activities.logos import NO_LOGOS, Logos
from director.card.header_feed import HeaderFeed
from director.card.header.renderer import HeaderedRenderer, InnerRenderer, LiveRenderer
from director.card.header.source import ActivityHeader, ClockHeader
from director.card.event.feed import EventFeed
from director.card.event.model import EventKit
from director.card.event.new_year.timeline import year_for
from director.card.event.still import current_song, render_still
from director.card.event_spec import event_spec
from director.card.feed import Camera, CardFeed, FeedDeps, Images, ListenableHa, Renderer, Tiles
from director.card.np_feed import NowPlayingFeed, NowPlayingLive, NpFeedDeps, NpRenderer, draw_np, np_inputs
from director.card.np_render import IconSource
from director.card.render import HaView, RenderResult
from director.card.render_pool import RenderPool, inline_pool
from director.card.snapshots import encode_jpeg
from director.card.test_card import TEST_CARD_ID
from director.clock import Clock
from director.map_tiles import resolve_key
from director.rules import CardSource, NowPlayingSource, StreamSource, is_camera_entity
from director.settings import EffectiveSettings

_LOGGER = logging.getLogger(__name__)
# A preview waits this long for missing tiles and the picture, then renders what it has.
PREVIEW_FETCH_TIMEOUT_S = 3.0
T = TypeVar("T")


def headed(renderer: Any, source: Any) -> Any:
    """`renderer` with its header set to a source's `clock` and `header_position` settings (only a stream has a
    position; every other source keeps its header at the top). An event card never has a clock, whatever its
    setting, so previews match the show. A renderer with no header (a test double) is returned as it is."""
    if not isinstance(renderer, (HeaderedRenderer, LiveRenderer)):
        return renderer
    event = isinstance(source, CardSource) and source.card.layout == "event"
    return renderer.with_clock(source.clock and not event).with_position(getattr(source, "header_position", "top"))


def with_header(renderer: InnerRenderer, tz: tzinfo, board: ActivityBoard | None = None,
                clock: Clock | None = None, logos: Logos = NO_LOGOS,
                rotation: CompactRotation | None = None, templates: frozenset[str] | None = None,
                alerts: AlertRotation | None = None) -> HeaderedRenderer:
    """`renderer` with the shared header painted over its frames: the clock, and beside it the island of the
    activity `board` selects (none: the clock alone). Every card, Now Playing and stream-overlay renderer goes
    through this, so no layout draws a clock of its own. `clock` times the header's transitions; `logos` serves the
    teams' logos to a score; `rotation` (one per board, shared by its feeds) picks the compact beside the island;
    `templates` limits which activity types it draws (default: all); `alerts` (also one per board) picks the
    weather alert on show."""
    source = (ClockHeader(tz) if board is None
              else ActivityHeader(tz, board, logos=logos, rotation=rotation, templates=templates, alerts=alerts))
    return HeaderedRenderer(renderer, source, clock)


@dataclass(frozen=True)
class NowPlayingKit:
    """What a Now Playing card needs: the service's live state, a fresh renderer per feed (each
    keeps its own static layer), and one renderer the previews share."""

    live: NowPlayingLive
    renderer: Callable[[], NpRenderer]
    preview: NpRenderer
    icons: IconSource | None = None  # the apps' icons; loop-only, read while gathering a frame's inputs


@dataclass(frozen=True)
class CardKit:
    renderer: Renderer
    ha: ListenableHa
    images: Images | None
    tiles: Tiles | None
    clock: Clock
    settings: Callable[[], EffectiveSettings]
    key_env: str | None
    environ: Mapping[str, str]
    # The setup wizard's test card (director.card.test_card), served for its reserved id.
    test_card: Callable[[], CardFeed] | None = None
    # Preview fetches that outlive their request; held so they finish instead of being collected.
    background: set[asyncio.Future] = field(default_factory=set, compare=False, repr=False)
    now_playing: NowPlayingKit | None = None
    camera: Camera | None = None
    # Draws a stream overlay's progress card as the panel's RGBA overlay (panel_render.PanelCardRenderer).
    panel_renderer: Renderer | None = None
    # A fresh renderer per feed, for renderers that keep per-frame state (HeaderedRenderer's inner frame): a
    # shared one would hand a header repaint another feed's frame. `renderer` and `panel_renderer` then serve
    # only previews and one-off frames. Unset: every feed shares them.
    new_renderer: Callable[[], Renderer] | None = None
    new_panel_renderer: Callable[[], Renderer] | None = None
    # `new_renderer` for an agenda card, whose header leaves the calendar activity out. Unset: as any card.
    new_agenda_renderer: Callable[[], Renderer] | None = None
    # A fresh header-only renderer (a `HeaderedRenderer` over `TransparentOverlay`) per feed, for a stream
    # with no overlay card: its composite still needs an overlay for the shared header.
    new_header_renderer: Callable[[], Any] | None = None
    # Seamless switching's hold card (director.card.hold_card), by the label it shows.
    hold_card: Callable[[str], CardFeed] | None = None
    # What an event card's feed and preview need (director.card.event).
    event: EventKit | None = None
    # What the header's islands read; `edited()` after settings are saved reaches every running feed.
    board: ActivityBoard | None = None
    # Where every render, repaint, preview and JPEG encode runs. The default runs them inline (tests).
    pool: RenderPool = field(default_factory=inline_pool, compare=False, repr=False)
    # One preview render at a time: the preview renderers keep per-frame state.
    preview_lock: asyncio.Lock = field(default_factory=asyncio.Lock, compare=False, repr=False)

    def hold_feed(self, label: str) -> CardFeed:
        if self.hold_card is None:
            raise LookupError("the hold card is not wired")
        return self.hold_card(label)

    def _now_playing(self, source_id: str) -> tuple[NowPlayingSource, NowPlayingKit] | None:
        source = self.settings().source(source_id)
        if not isinstance(source, NowPlayingSource):
            return None
        if self.now_playing is None:
            raise LookupError("Now Playing is not wired")
        return source, self.now_playing

    def _card(self, source_id: str) -> tuple[CardSource, EffectiveSettings]:
        current = self.settings()
        source = current.source(source_id)
        if not isinstance(source, CardSource):
            raise LookupError(f"no card source {source_id!r}")
        return source, current

    def _deps(self, current: EffectiveSettings) -> FeedDeps:
        tiles = current.map_tiles
        return FeedDeps(renderer=self.renderer, ha=self.ha, images=self.images, tiles=self.tiles,
                        clock=self.clock, map_tiles=tiles, api_key=resolve_key(tiles, self.key_env, self.environ),
                        camera=self.camera, pool=self.pool)

    def _feed_renderer(self, layout: str) -> Renderer:
        factory = self.new_agenda_renderer if layout in ("agenda", "briefing") else None  # both list the events
        factory = factory or self.new_renderer
        return self.renderer if factory is None else factory()

    def api_key(self) -> str | None:
        return resolve_key(self.settings().map_tiles, self.key_env, self.environ)

    def env_key_set(self) -> bool:
        """Whether the YAML-named env var holds a tile key. Never the key or the variable's name."""
        return bool(self.key_env) and bool(self.environ.get(self.key_env))

    def map_ready(self) -> bool:
        """Whether cards can draw maps now: a keyed template needs a key from settings or env."""
        return self.settings().map_tiles.usable(self.api_key())

    def feed(self, source_id: str) -> CardFeed | NowPlayingFeed | EventFeed:
        """A fresh feed for one activation of a saved card, Now Playing source or the test card.
        Raises LookupError otherwise."""
        if source_id == TEST_CARD_ID and self.test_card is not None:
            return self.test_card()
        playing = self._now_playing(source_id)
        if playing is not None:
            source, np = playing
            deps = NpFeedDeps(headed(np.renderer(), source), np.live, self.clock, self.pool, np.icons)
            return NowPlayingFeed(source.now_playing.key, deps)
        source, current = self._card(source_id)
        if source.card.layout == "event":  # its own feed: it animates, and adds its own header
            if self.event is None:
                raise LookupError("event cards are not wired")
            spec = event_spec(source.card)
            extra = {}
            if spec.kind == "new_year":  # read as it is saved, so it can be corrected during the countdown
                extra["delay"] = partial(self._playback_delay, source.id, spec.playback_delay_s)
            return EventFeed(source.id, spec, self.event, self.clock, self.pool, **extra)
        renderer = headed(self._feed_renderer(source.card.layout), source)
        return CardFeed(source, replace(self._deps(current), renderer=renderer))

    def _playback_delay(self, source_id: str, fallback: float) -> float:
        """The saved card's delay now; `fallback` once it is no longer a New Year card."""
        source = self.settings().source(source_id)
        event = source.card.event if isinstance(source, CardSource) else None
        return fallback if event is None or event.type != "new_year" else event.playback_delay_s

    def overlay_feed(self, source_id: str) -> CardFeed | HeaderFeed:
        """A fresh overlay feed for one activation of a saved stream: its progress panel (the card's
        picture is dropped, the video is its picture), else a header-only frame. Raises LookupError
        unless it is a saved stream."""
        current = self.settings()
        source = current.source(source_id)
        if not isinstance(source, StreamSource):
            raise LookupError(f"no stream source {source_id!r}")
        if source.overlay is None:
            if self.new_header_renderer is None:
                raise LookupError("stream headers are not wired")
            return HeaderFeed(headed(self.new_header_renderer(), source), self.clock, self.pool,
                              source_id=source.id)
        if self.panel_renderer is None:
            raise LookupError("stream overlays are not wired")
        card = source.overlay.card.model_copy(update={"image_entity": None, "image_crop": None})
        panel = CardSource(id=source.id, name=source.name, kind="card", card=card)
        renderer = self.panel_renderer if self.new_panel_renderer is None else self.new_panel_renderer()
        return CardFeed(panel, replace(self._deps(current), renderer=headed(renderer, source)))

    def frame(self, source_id: str, image: Image.Image | None = None, *, view: HaView | None = None,
              now: datetime | None = None, image_at: datetime | None = None) -> RenderResult:
        """One frame of a saved card from the current HA state and cached tiles (no fetching), drawn here.

        `view` and `now` replace the live HA state and the clock, for replaying a past moment.
        `image_at` is when a camera still was taken."""
        return self._frame_job(source_id, image, view=view, now=now, image_at=image_at)()

    def _frame_job(self, source_id: str, image: Image.Image | None = None, *, view: HaView | None = None,
                   now: datetime | None = None, image_at: datetime | None = None) -> Callable[[], RenderResult]:
        """`frame`'s render as a job for the pool; settings, deps and the tile lookup are resolved here."""
        source, current = self._card(source_id)
        deps = self._deps(current)
        template, key, tiles = deps.map_tiles.url_template, deps.api_key, self.tiles
        lookup = (lambda z, x, y: tiles.cached(template, z, x, y, key)) if tiles is not None else (lambda z, x, y: None)
        return partial(headed(self.renderer, source).render, source.card, self.ha if view is None else view,
                       self.clock.now() if now is None else now, image=image, tile=lookup,
                       map_tiles=deps.map_tiles, api_key=key, image_at=image_at)

    async def _preview_render(self, job: Callable[[], T]) -> T:
        """`job` on the pool, one preview at a time. A cancelled caller still holds the lock until the job is done,
        so the next preview never shares the renderers with it."""
        async with self.preview_lock:
            running = asyncio.ensure_future(self.pool.run("preview", job))
            try:
                return await asyncio.shield(running)
            except asyncio.CancelledError:
                await asyncio.wait({running})
                raise

    async def jpeg(self, image: Image.Image) -> bytes:
        """`image` as a JPEG, encoded on the pool."""
        return await self.pool.run("preview", encode_jpeg, image)

    async def run_preview(self, fn: Callable[..., T], *args: Any) -> T:
        """Other preview Pillow work (a replay's tag) on the pool."""
        return await self.pool.run("preview", fn, *args)

    async def preview(self, source_id: str, *, view: HaView | None = None, now: datetime | None = None,
                      picture: Image.Image | None = None, skip_picture_fetch: bool = False) -> Image.Image:
        """A frame for the editor: fetch the tiles and picture the first render lacks, wait up to
        PREVIEW_FETCH_TIMEOUT_S for them, then render again. Raises LookupError unless it is a saved card.

        A replay passes its own `view` and `now`, and a stand-in `picture` with `skip_picture_fetch`
        (the live image entity says nothing about the past). Now Playing keeps no history, so it
        previews only the present."""
        playing = self._now_playing(source_id)
        if playing is not None:
            if view is not None or now is not None:
                raise LookupError("Now Playing has no history to replay")
            source, np = playing
            renderer = headed(np.preview, source)
            inputs = np_inputs(NpFeedDeps(renderer, np.live, self.clock, icons=np.icons), source.now_playing.key)
            return (await self._preview_render(partial(draw_np, renderer, inputs))).image
        source, current = self._card(source_id)
        if source.card.layout == "event" and self.event is not None and view is None and now is None:
            return await self._event_preview(source, self.event)
        first = await self._preview_render(self._frame_job(source_id, picture, view=view, now=now))
        fetches = [*self._tile_fetches(current, first.missing_tiles)]
        fetch = None if skip_picture_fetch else self._picture_fetch(source)
        if fetch is not None:
            fetches.append(fetch)
        if not fetches:
            return first.image
        fetched = await self._gather_until_timeout(fetches, fetch)
        taken = self.clock.now() if fetched is not None and is_camera_entity(source.card.image_entity) else None
        job = self._frame_job(source_id, fetched if fetched is not None else picture, view=view, now=now,
                              image_at=taken)
        return (await self._preview_render(job)).image

    async def _event_preview(self, source: CardSource, event: EventKit) -> Image.Image:
        """The event card's still with the song playing now; its header (alerts only) is empty in a preview."""
        spec = event_spec(source.card)
        if spec.kind == "new_year":
            year = year_for(self.clock.now().astimezone(event.zone()))
            return (await self._preview_render(partial(render_still, spec, None, event.size, year))).image
        song = current_song(event.live, spec.player)
        return (await self._preview_render(partial(render_still, spec, song, event.size))).image

    def _tile_fetches(self, current: EffectiveSettings, missing) -> list[Awaitable[object]]:
        tiles = self.tiles
        if tiles is None:
            return []
        template, key = current.map_tiles.url_template, self.api_key()
        return [tiles.get(template, *ref, key) for ref in missing]

    async def picture(self, entity_id: str) -> Image.Image | None:
        """The current picture of an image.* or camera.* entity, for sizing a crop and for the crop
        editor; None when it can't be fetched. The entity need not be in HA's state table."""
        if is_camera_entity(entity_id):
            return None if self.camera is None else await self.camera.snapshot(entity_id)
        entity = self.ha.entity(entity_id)
        if self.images is None:
            return None
        return await self.images.get(entity_id, entity.state if entity is not None else "")

    def _picture_fetch(self, source: CardSource) -> Awaitable[Image.Image | None] | None:
        entity_id = source.card.image_entity
        entity = None if entity_id is None else self.ha.entity(entity_id)
        if entity is None:
            return None
        if is_camera_entity(entity_id):
            return None if self.camera is None else self.camera.snapshot(entity_id)
        return None if self.images is None else self.images.get(entity_id, entity.state)

    async def _gather_until_timeout(self, fetches: list[Awaitable[object]],
                                    picture: Awaitable[Image.Image | None] | None) -> Image.Image | None:
        tasks = [asyncio.ensure_future(f) for f in fetches]
        for task in tasks:
            self.background.add(task)
            task.add_done_callback(self.background.discard)
            task.add_done_callback(_note_failure)
        picture_task = tasks[-1] if picture is not None else None
        timer = asyncio.ensure_future(self.clock.sleep(PREVIEW_FETCH_TIMEOUT_S))
        all_done = asyncio.ensure_future(asyncio.wait(tasks))
        try:
            await asyncio.wait({timer, all_done}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()
            all_done.cancel()  # fetches still running finish in the background and fill the caches
        if picture_task is None or not picture_task.done() or picture_task.cancelled():
            return None
        return None if picture_task.exception() is not None else picture_task.result()


def _note_failure(task: asyncio.Future) -> None:
    if not task.cancelled() and task.exception() is not None:
        _LOGGER.debug("preview fetch failed: %s", type(task.exception()).__name__)
