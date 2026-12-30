"""The Now Playing service: one long-lived link per paired Apple TV, and what each one plays.

Each device gets a task that connects (rescanning its address), listens for push updates and
polls `metadata.playing()` every POLL_S. On MRP that poll reads pyatv's own cached state, so it
recovers a push callback that errored but says nothing about an Apple TV that stopped sending
state over a link that stays up (plan risk 1). So a playing, seeking or loading device with no push
for STALE_CHECK_S is checked over a second, fresh link, which replaces the old one once it has an
answer; until then the old link and its state stay, and only CHECK_FAILURES_MAX failed checks in
a row end them. A failed connect or a lost link retries with
backoff from 1 s, doubling to 60 s, reset after each successful connect; while it is down the
state is `unknown`. A task that hits an unexpected error drops its link and starts over, with a
backoff that keeps doubling until a poll succeeds again. Rejected credentials mark the device "needs re-pair" and stop its retries
until `reconcile()` (after a re-pair or any library change).

State changes go through the pure reducer (director.now_playing_state). A play-state, app or
status change wakes the runner (`on_change`); any change the card shows tells the listeners
(the card feeds). Artwork is fetched only when its hash changes, at most MAX_ARTWORK_BYTES a
body, decoded with a pixel cap, shrunk to the card and kept in a bounded LRU. The installed
app list (Companion) loads once after the first connect and again on demand, single-flight.
"""

from __future__ import annotations

import asyncio
import io
import itertools
import logging
import math
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from PIL import Image

from director.apple_tv_pyatv import LinkError, NeedsRepair, Refused, Unreachable, link_error
from director.apple_tv_store import AppleTv, AppleTvCreds, Library
from director.clock import Clock
from director.ha_image import open_untrusted
from director.now_playing_state import (
    ArtworkLoaded,
    AuthFailed,
    Connected,
    Connecting,
    Event,
    Lost,
    NpState,
    Poll,
    Push,
    Reset,
    Sample,
    reduce,
)
from director.np_metadata import normalise

_LOGGER = logging.getLogger(__name__)

POLL_S = 15.0
POLL_TIMEOUT_S = 10.0  # a poll that hangs this long counts as a lost link
STALE_CHECK_S = 300.0  # a kept state with no push for this long is verified over a fresh link
SETTLE_S = 6.0  # how long a fresh link gets to hear the state before "idle" is believed
SETTLE_POLL_S = 1.0
CHECK_TIMEOUT_S = 30.0  # the whole check: scan, connect and settle
CHECK_FAILURES_MAX = 3  # failed checks in a row before the old link is given up
KEPT_STATES = frozenset({"playing", "seeking", "loading"})  # these keep a rule matching
BACKOFF_START_S = 1.0
BACKOFF_MAX_S = 60.0
MAX_ARTWORK_BYTES = 2 * 1024 * 1024
ARTWORK_CACHE_BYTES = 16 * 1024 * 1024
MAX_ARTWORK_PIXELS = 40_000_000  # refused before decoding (decompression bombs)
ARTWORK_SIDE = 1088  # the card never draws artwork larger than its own side
MISSING_ARTWORK_MEMORY = 64  # hashes known to have no (usable) artwork


class NotPaired(Exception):
    """The device's app list (Companion) isn't paired."""


class LinkLike(Protocol):
    def start(self, on_sample: Callable[[Sample], None], on_lost: Callable[[LinkError], None]) -> None: ...

    async def poll(self) -> Sample: ...

    async def artwork(self) -> bytes | None: ...

    async def app_list(self) -> list[tuple[str, str]]: ...

    def close(self) -> None: ...


class BoundaryLike(Protocol):
    async def connect(self, device: AppleTv, creds: AppleTvCreds) -> LinkLike: ...


class StoreLike(Protocol):
    @property
    def library(self) -> Library: ...

    def creds(self, device_id: str) -> AppleTvCreds | None: ...

    def note_app(self, device_id: str, bundle_id: str, name: str | None) -> Library: ...


Listener = Callable[[str], None]  # called with the device id whose card should redraw


@dataclass(eq=False)
class _Device:
    """One device's runtime. Mutable and private to the service."""

    token: int
    task: asyncio.Task | None = None
    link: LinkLike | None = None
    retry_at: float | None = None
    apps: list[tuple[str, str]] | None = None
    apps_inflight: asyncio.Future | None = None
    art_inflight: set[str] = field(default_factory=set)
    check_connect: asyncio.Task | None = None  # may outlive the check that started it
    restart_s: float = BACKOFF_START_S  # the wait after the next unexpected error


@dataclass(eq=False)
class _Feed:
    """One started link and what it has reported. Mutable and private to the service."""

    link: LinkLike
    lost: asyncio.Future
    heard_at: float  # the last push, or when the link was taken into use
    pushed: asyncio.Event = field(default_factory=asyncio.Event)
    latest: Sample | None = None  # the last pushed sample
    failed_checks: int = 0  # in a row


def _definite(sample: Sample | None, shown: NpState) -> bool:
    """Whether a fresh link's reading can be believed before SETTLE_S is over.

    Before pyatv has heard anything it reads "idle", exactly like an idle Apple TV, and state can
    arrive before metadata. So only a kept state counts early, and only with the app, title and
    artwork wherever the shown state has them.
    """
    if sample is None or sample.play_state not in KEPT_STATES:
        return False
    read = normalise(sample)
    return all(had is None or has is not None for had, has in (
        (shown.app_id, read.app_id), (shown.title, read.title), (shown.artwork_hash, read.artwork_id)))


def decode_artwork(data: bytes) -> Image.Image | None:
    """Untrusted bytes to an RGB image no larger than the card, or None. Never raises."""
    if not data or len(data) > MAX_ARTWORK_BYTES:
        return None
    try:
        image = open_untrusted(data, MAX_ARTWORK_PIXELS, _card_artwork)
    except Exception as exc:  # noqa: BLE001 - any decoder failure means no artwork
        _LOGGER.info("artwork could not be decoded: %s", type(exc).__name__)
        return None
    if image is None:
        _LOGGER.info("artwork was refused or could not be decoded")
    return image


def _card_artwork(image: Image.Image) -> Image.Image:
    image.draft("RGB", (ARTWORK_SIDE, ARTWORK_SIDE))  # a JPEG decodes no larger than needed
    rgb = image.convert("RGB")
    rgb.thumbnail((ARTWORK_SIDE, ARTWORK_SIDE), Image.LANCZOS)
    return rgb


def _ending(error: LinkError) -> str:
    return "repair" if isinstance(error, NeedsRepair) else "lost"


class _ArtworkCache:
    """hash -> image, least recently used out first, bounded by decoded bytes."""

    def __init__(self, budget: int) -> None:
        self._budget = budget
        self._items: OrderedDict[str, Image.Image] = OrderedDict()
        self._missing: OrderedDict[str, None] = OrderedDict()

    def get(self, key: str) -> Image.Image | None:
        image = self._items.get(key)
        if image is not None:
            self._items.move_to_end(key)
        return image

    def known(self, key: str) -> bool:
        return key in self._items or key in self._missing

    def put(self, key: str, image: Image.Image | None) -> None:
        if image is None:
            self._missing[key] = None
            while len(self._missing) > MISSING_ARTWORK_MEMORY:
                self._missing.popitem(last=False)
            return
        self._items[key] = image
        self._items.move_to_end(key)
        while sum(_size(i) for i in self._items.values()) > self._budget and len(self._items) > 1:
            self._items.popitem(last=False)


def _size(image: Image.Image) -> int:
    return image.width * image.height * len(image.getbands())


class NowPlayingService:
    def __init__(self, store: StoreLike, boundary: BoundaryLike, clock: Clock, on_change: Callable[[], None],
                 poll_s: float = POLL_S, on_app: Callable[[str], None] | None = None) -> None:
        self._store = store
        self._on_app = on_app  # an app was seen playing (the icon resolver prefetches its icon)
        self._boundary = boundary
        self._clock = clock
        self._on_change = on_change
        self._poll_s = poll_s
        self._states: dict[str, NpState] = {}
        self._devices: dict[str, _Device] = {}
        self._listeners: dict[int, Listener] = {}
        self._art = _ArtworkCache(ARTWORK_CACHE_BYTES)
        self._background: set[asyncio.Task] = set()
        self._tokens = itertools.count(1)
        self._keys = itertools.count()
        self._closed = False

    # ---- read side ------------------------------------------------------------------------------

    def snapshot(self) -> dict[str, NpState]:
        """Every library device's state (connecting until its link reports), by device id."""
        return {d.id: self._states.get(d.id, NpState()) for d in self._store.library.devices}

    def state(self, device_id: str) -> NpState | None:
        if self._store.library.get(device_id) is None:
            return None
        return self._states.get(device_id, NpState())

    def name(self, device_id: str) -> str | None:
        device = self._store.library.get(device_id)
        return None if device is None else device.name

    def retry_in(self, device_id: str) -> int | None:
        """Whole seconds until the next connect attempt, while waiting for one."""
        dev = self._devices.get(device_id)
        if dev is None or dev.retry_at is None:
            return None
        return max(0, math.ceil(dev.retry_at - self._clock.monotonic()))

    def artwork(self, device_id: str) -> Image.Image | None:
        """The current item's artwork (shared: callers must not modify it), or None."""
        state = self._states.get(device_id)
        return None if state is None or state.artwork_hash is None else self._art.get(state.artwork_hash)

    def apps(self, device_id: str) -> list[tuple[str, str]] | None:
        """The installed apps as (bundle id, name), once loaded; None without them."""
        dev = self._devices.get(device_id)
        return None if dev is None or dev.apps is None else list(dev.apps)

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        key = next(self._keys)
        self._listeners[key] = listener
        return lambda: self._listeners.pop(key, None) and None

    # ---- lifecycle ------------------------------------------------------------------------------

    def start(self) -> None:
        self.reconcile()

    async def run(self) -> None:
        """Keep every device's link until cancelled (alongside the HA client)."""
        self.start()
        try:
            await asyncio.Event().wait()
        finally:
            await self.close()

    def reconcile(self, restart: frozenset[str] = frozenset()) -> None:
        """Match the links to the library: start new devices, stop removed ones, and restart
        those in `restart` (just re-paired) or waiting for a re-pair."""
        if self._closed:
            return
        library = self._store.library
        for device_id in [i for i in self._devices if i not in library.ids]:
            self._stop(device_id)
            self._states.pop(device_id, None)
            self._notify(device_id)
        for device in library.devices:
            state = self._states.get(device.id)
            if device.id not in self._devices:
                self._launch(device.id)
            elif device.id in restart or (state is not None and state.status == "needs_repair"):
                apps = self._devices[device.id].apps if device.paired.companion else None
                self._stop(device.id)
                self._states[device.id], _ = reduce(state or NpState(), Reset(), {})
                self._launch(device.id, apps)

    async def close(self) -> None:
        self._closed = True
        tasks = [d.task for d in self._devices.values() if d.task is not None] + list(self._background)
        for device_id in list(self._devices):
            self._stop(device_id)
        for task in self._background:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._background.clear()

    def _launch(self, device_id: str, apps: list[tuple[str, str]] | None = None) -> None:
        dev = _Device(next(self._tokens), apps=apps)
        self._devices[device_id] = dev
        dev.task = asyncio.create_task(self._run_device(device_id, dev))

    def _stop(self, device_id: str) -> None:
        dev = self._devices.pop(device_id, None)
        if dev is None:
            return
        if dev.task is not None and dev.task is not asyncio.current_task():
            dev.task.cancel()  # its finally closes the link
        if dev.apps_inflight is not None:
            dev.apps_inflight.cancel()

    # ---- one device -----------------------------------------------------------------------------

    async def _run_device(self, device_id: str, dev: _Device) -> None:
        """Keep the device linked, starting over after an unexpected error."""
        while True:
            try:
                await self._keep_linked(device_id, dev)
                return
            except Exception as exc:  # noqa: BLE001 - a dead task would stay "connected" forever
                state = self._states.get(device_id, NpState())
                if self._devices.get(device_id) is not dev or state.status == "needs_repair":
                    return
                _LOGGER.error("now playing for %s failed, restarting: %s", device_id, type(exc).__name__)
            try:
                self._apply(device_id, dev, Lost())  # _session has closed the link
            except Exception as exc:  # noqa: BLE001 - reporting may be what failed
                _LOGGER.error("reporting the loss failed: %s", type(exc).__name__)
            await self._wait_retry(dev, dev.restart_s)
            dev.restart_s = min(dev.restart_s * 2, BACKOFF_MAX_S)

    async def _keep_linked(self, device_id: str, dev: _Device) -> None:
        """Connect, hold the link, and reconnect, until the device is gone or needs a re-pair."""
        delay = BACKOFF_START_S
        while True:
            device = self._store.library.get(device_id)
            if device is None:
                return
            creds = self._store.creds(device_id)
            if creds is None:
                self._apply(device_id, dev, AuthFailed())
                return
            self._apply(device_id, dev, Connecting())
            try:
                link = await self._boundary.connect(device, creds)
            except NeedsRepair:
                self._apply(device_id, dev, AuthFailed())
                return
            except LinkError:
                await self._wait_retry(dev, delay)
                delay = min(delay * 2, BACKOFF_MAX_S)
                continue
            delay = BACKOFF_START_S
            if await self._session(device_id, dev, device, link) == "repair":
                self._apply(device_id, dev, AuthFailed())
                return
            self._apply(device_id, dev, Lost())
            await self._wait_retry(dev, delay)
            delay = min(delay * 2, BACKOFF_MAX_S)

    async def _wait_retry(self, dev: _Device, delay: float) -> None:
        dev.retry_at = self._clock.monotonic() + delay
        try:
            await self._clock.sleep(delay)
        finally:
            dev.retry_at = None

    async def _session(self, device_id: str, dev: _Device, device: AppleTv, link: LinkLike) -> str:
        """Push updates plus polls until the link is lost ("lost") or its credentials fail ("repair")."""
        dev.link = link
        try:
            self._apply(device_id, dev, Connected())
            feed = self._listen(device_id, dev, link)
            if device.paired.companion and dev.apps is None:
                self._spawn(self._load_apps_quietly(device_id, dev))
            while True:
                try:
                    sample = await self._bounded(feed.link.poll(), feed.lost)
                except NeedsRepair:
                    return "repair"
                except (LinkError, TimeoutError):
                    return "lost"
                if sample is None:  # the link was lost meanwhile
                    return _ending(feed.lost.result())
                self._apply(device_id, dev, Poll(sample, self._clock.now()))
                dev.restart_s = BACKOFF_START_S
                await self._first(self._clock.sleep(self._poll_s), feed.lost)
                if feed.lost.done():
                    return _ending(feed.lost.result())
                if self._is_stale(device_id, feed):
                    checked = await self._check(device_id, dev, device, feed)
                    if isinstance(checked, str):
                        return checked
                    feed = checked
        finally:
            current, dev.link = dev.link, None
            if current is not None:
                current.close()

    def _listen(self, device_id: str, dev: _Device, link: LinkLike) -> _Feed:
        """Start `link`. Its pushes are applied only while it is the device's link."""
        feed = _Feed(link, asyncio.get_running_loop().create_future(), self._clock.monotonic())

        def on_lost(error: LinkError) -> None:
            if not feed.lost.done():
                feed.lost.set_result(error)

        def on_sample(sample: Sample) -> None:
            feed.latest = sample
            feed.heard_at = self._clock.monotonic()
            feed.failed_checks = 0
            feed.pushed.set()
            if dev.link is link:
                self._apply(device_id, dev, Push(sample, self._clock.now()))

        link.start(on_sample, on_lost)
        return feed

    # ---- a silent link ----------------------------------------------------------------------------

    def _is_stale(self, device_id: str, feed: _Feed) -> bool:
        state = self._states.get(device_id, NpState())
        return state.play_state in KEPT_STATES and self._clock.monotonic() - feed.heard_at >= STALE_CHECK_S

    async def _check(self, device_id: str, dev: _Device, device: AppleTv, old: _Feed) -> _Feed | str:
        """Verify a silent link over a fresh one, make-before-break.

        Returns the feed to carry on with: the fresh one, now the device's link, or `old` if it
        pushed meanwhile or the check failed (tried again after the next poll). Else how the
        session ends.
        """
        old.pushed.clear()
        fresh = asyncio.ensure_future(self._open_fresh(device_id, dev, device))
        adopted = False
        try:
            await self._first(fresh, old.lost, old.pushed.wait(), self._clock.sleep(CHECK_TIMEOUT_S))
            if old.lost.done():
                return _ending(old.lost.result())
            if old.pushed.is_set():
                return old
            if not fresh.done():
                return self._check_failed(old, "timed out")
            try:
                feed, sample = fresh.result()
            except LinkError as exc:
                return self._check_failed(old, exc.kind)
            adopted = True
            dev.link = feed.link  # first, so nothing the old link still says is applied
            old.link.close()
            feed.heard_at = self._clock.monotonic()
            self._apply(device_id, dev, Poll(sample, self._clock.now()))
            return feed
        finally:
            if not adopted:
                fresh.cancel()
                result, = await asyncio.gather(fresh, return_exceptions=True)
                if isinstance(result, tuple):
                    result[0].link.close()

    @staticmethod
    def _check_failed(old: _Feed, why: str) -> _Feed | str:
        """One failure says little about a show; several in a row end the session as lost, and
        the ordinary reconnect finds out what is wrong (re-pair included)."""
        old.failed_checks += 1
        _LOGGER.info("checking a silent Apple TV link failed (%d of %d): %s",
                     old.failed_checks, CHECK_FAILURES_MAX, why)
        return "lost" if old.failed_checks >= CHECK_FAILURES_MAX else old

    async def _open_fresh(self, device_id: str, dev: _Device, device: AppleTv) -> tuple[_Feed, Sample]:
        """A second link and its first believable reading. Closes the link unless it returns it."""
        link = await self._connect_apart(dev, device)
        try:
            feed = self._listen(device_id, dev, link)
            return feed, await self._settled(feed, self._states.get(device_id, NpState()))
        except BaseException:
            link.close()
            raise

    async def _connect_apart(self, dev: _Device, device: AppleTv) -> LinkLike:
        """Connect in a task of its own. Cancelling this abandons the connect, never cancels it:
        a cancelled pyatv connect leaks its session. A late link is closed instead."""
        creds = self._store.creds(device.id)
        if creds is None:
            raise NeedsRepair()
        if dev.check_connect is not None and not dev.check_connect.done():
            raise Refused()  # an abandoned connect is still running: don't pile up another
        wanted: asyncio.Future[LinkLike] = asyncio.get_running_loop().create_future()
        dev.check_connect = self._spawn(self._hand_over(device, creds, wanted))
        try:
            return await asyncio.shield(wanted)
        except asyncio.CancelledError:
            if not wanted.cancel() and wanted.exception() is None:
                wanted.result().close()  # it arrived just as the check was abandoned
            raise

    async def _hand_over(self, device: AppleTv, creds: AppleTvCreds, wanted: asyncio.Future) -> None:
        try:
            link = await self._boundary.connect(device, creds)
        except Exception as exc:  # noqa: BLE001 - mapped, for whoever still waits
            if not wanted.done():
                wanted.set_exception(link_error(exc))
            return
        if wanted.done():
            link.close()
        else:
            wanted.set_result(link)

    async def _settled(self, feed: _Feed, shown: NpState) -> Sample:
        """The first definite push or poll, else whatever it reads once SETTLE_S has passed."""
        deadline = self._clock.monotonic() + SETTLE_S
        while True:
            if feed.lost.done():
                raise feed.lost.result()
            feed.pushed.clear()
            sample = feed.latest
            if not _definite(sample, shown):
                sample = await feed.link.poll()
            left = deadline - self._clock.monotonic()
            if _definite(sample, shown) or left <= 0:
                return sample
            await self._first(self._clock.sleep(min(SETTLE_POLL_S, left)), feed.pushed.wait(), feed.lost)

    async def _bounded(self, poll: Awaitable[Sample], lost: asyncio.Future) -> Sample | None:
        """The poll's result; None if the link is lost first; TimeoutError past POLL_TIMEOUT_S."""
        task = asyncio.ensure_future(poll)
        await self._first(asyncio.shield(task), lost, self._clock.sleep(POLL_TIMEOUT_S))
        if task.done():
            return task.result()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if lost.done():
            return None
        _LOGGER.info("an Apple TV poll timed out")
        raise TimeoutError

    @staticmethod
    async def _first(*aws: Awaitable[Any]) -> None:
        """Wait for the first of `aws` to finish; cancel the rest (futures passed in are left alone)."""
        tasks = [a if isinstance(a, asyncio.Future) else asyncio.ensure_future(a) for a in aws]
        owned = [t for t, a in zip(tasks, aws) if t is not a]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in owned:
                task.cancel()
            await asyncio.gather(*owned, return_exceptions=True)

    # ---- state ------------------------------------------------------------------------------------

    def _apply(self, device_id: str, dev: _Device, event: Event) -> None:
        if self._devices.get(device_id) is not dev:
            return  # a stopped or replaced link reporting late
        old = self._states.get(device_id, NpState())
        new, changed = reduce(old, event, dict(dev.apps or ()))
        self._states[device_id] = new
        if new.playing and new.app_id and (new.app_id != old.app_id or not old.playing):
            self._note_app(device_id, new)
        self._want_artwork(device_id, dev, new)
        if changed.wake:
            self._on_change()
        if changed.render:
            self._notify(device_id)

    def _note_app(self, device_id: str, state: NpState) -> None:
        try:
            self._store.note_app(device_id, state.app_id or "", state.app_name)
        except OSError as exc:
            _LOGGER.warning("could not remember the app seen playing (%s)", exc.strerror)
        if self._on_app is not None and state.app_id:
            try:
                self._on_app(state.app_id)
            except Exception as exc:  # noqa: BLE001 - an icon prefetch must never break the link
                _LOGGER.error("app seen callback failed: %s", type(exc).__name__)

    def _notify(self, device_id: str) -> None:
        for listener in tuple(self._listeners.values()):
            try:
                listener(device_id)
            except Exception as exc:  # noqa: BLE001 - one listener must not break the others
                _LOGGER.error("now playing listener failed: %s", type(exc).__name__)

    # ---- artwork ----------------------------------------------------------------------------------

    def _want_artwork(self, device_id: str, dev: _Device, state: NpState) -> None:
        key = state.artwork_hash
        if key is None or dev.link is None or self._art.known(key) or key in dev.art_inflight:
            return
        dev.art_inflight.add(key)
        self._spawn(self._fetch_artwork(device_id, dev, dev.link, key))

    async def _fetch_artwork(self, device_id: str, dev: _Device, link: LinkLike, key: str) -> None:
        try:
            data = await link.artwork()
        except LinkError as exc:
            _LOGGER.info("artwork fetch failed: %s", exc.kind)
            return  # not remembered: asked again on the next update
        finally:
            dev.art_inflight.discard(key)
        self._art.put(key, None if data is None else decode_artwork(data))
        if self._art.get(key) is not None:
            self._apply(device_id, dev, ArtworkLoaded(key))

    # ---- apps -------------------------------------------------------------------------------------

    async def refresh_apps(self, device_id: str) -> list[tuple[str, str]]:
        """Load the installed apps now (single-flight). LookupError, NotPaired or Unreachable."""
        device = self._store.library.get(device_id)
        if device is None:
            raise LookupError(device_id)
        if not device.paired.companion:
            raise NotPaired(device_id)
        dev = self._devices.get(device_id)
        if dev is None or dev.link is None:
            raise Unreachable()
        return await self._load_apps(dev, dev.link)

    async def _load_apps(self, dev: _Device, link: LinkLike) -> list[tuple[str, str]]:
        if dev.apps_inflight is None:
            fut = asyncio.ensure_future(link.app_list())
            dev.apps_inflight = fut

            def done(f: asyncio.Future) -> None:
                if dev.apps_inflight is f:
                    dev.apps_inflight = None
                if not f.cancelled() and f.exception() is None:
                    dev.apps = list(f.result())

            fut.add_done_callback(done)
        return list(await asyncio.shield(dev.apps_inflight))

    async def _load_apps_quietly(self, device_id: str, dev: _Device) -> None:
        link = dev.link
        if link is None:
            return
        try:
            await self._load_apps(dev, link)
        except LinkError as exc:
            _LOGGER.info("the app list did not load: %s", exc.kind)

    def _spawn(self, coro: Awaitable[None]) -> asyncio.Task:
        task = asyncio.ensure_future(coro)
        self._background.add(task)
        task.add_done_callback(self._background_done)
        return task

    def _background_done(self, task: asyncio.Task) -> None:
        self._background.discard(task)
        if not task.cancelled() and task.exception() is not None:
            _LOGGER.error("now playing task failed: %s", type(task.exception()).__name__)
