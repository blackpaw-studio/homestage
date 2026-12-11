"""Team logos for the score template.

The URLs come from Home Assistant, so they are untrusted input: only https, only hosts on an allowlist, no
credentials, no other port, and no redirects (the fetch refuses every one, so a hop off the list never happens). A
body is capped at 5 MB and a decode at 16 MP, and every fetch has a timeout.

`get` never waits. The first ask schedules the fetch and answers None (the island draws a crest in the team's
colour); when the image arrives it is cached, `version` moves, and `on_ready` tells the header to repaint. A
failure is remembered for a minute, so a dead URL costs one fetch a minute, not one per frame.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections import OrderedDict
from collections.abc import Callable, Collection, Coroutine
from typing import Any, Protocol
from urllib.parse import urlsplit

from PIL import Image

from director.app_icons.fetch import CappedFetch, http_fetch
from director.app_icons.image import open_icon
from director.clock import Clock

_LOGGER = logging.getLogger(__name__)

LOGO_MAX_BYTES = 5 * 1024 * 1024
LOGO_MAX_PIXELS = 16_000_000
LOGO_SIDE = 128  # the longest side a cached logo keeps; the island draws it at about 54 px
FETCH_TIMEOUT_S = 10.0
NEGATIVE_TTL_S = 60.0
CAPACITY = 64
HTTPS_PORT = 443

Schedule = Callable[[Coroutine[Any, Any, None]], None]


class Logos(Protocol):
    """What a template needs: a logo if there is one now, and a counter that moves when one arrives."""

    @property
    def version(self) -> int: ...

    def get(self, url: str) -> Image.Image | None: ...


class NoLogos:
    """No logo source: every team gets its crest."""

    version = 0

    def get(self, url: str) -> Image.Image | None:
        return None


NO_LOGOS = NoLogos()


def logo_fetch(session: Any, version: str) -> CappedFetch:
    """The real fetch, from app_icons: one GET with a total timeout, a generic User-Agent, a capped body, and a
    redirect of any kind a failure."""
    return http_fetch(session, version, FETCH_TIMEOUT_S)


def loop_scheduler(loop: asyncio.AbstractEventLoop) -> Schedule:
    """Runs a store's fetches on `loop`, from whichever thread asked (the render may be off the loop)."""
    tasks: set[asyncio.Task] = set()

    def start(coro: Coroutine[Any, Any, None]) -> None:
        task = loop.create_task(coro)
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    return lambda coro: loop.call_soon_threadsafe(start, coro)


def logo_scheduler() -> Schedule:
    """A scheduler on the running loop; with none (a one-off build) it refuses, which the store treats as a failed
    fetch, so no logo ever comes and the crest is drawn."""
    try:
        return loop_scheduler(asyncio.get_running_loop())
    except RuntimeError:
        def refuse(_: Coroutine[Any, Any, None]) -> None:
            raise RuntimeError("no event loop to fetch logos on")

        return refuse


def allowed(url: str, hosts: Collection[str]) -> bool:
    """Whether `url` is an https URL for a plain host on the list: no credentials, no port but 443.

    The list is the operator's: a host they add is trusted to resolve to a public address (the name is not
    re-checked against private ranges), and the default ESPN host is unaffected."""
    if not url or any(ord(c) <= 0x20 or ord(c) >= 0x7F for c in url):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (parts.scheme == "https" and parts.hostname is not None and parts.hostname.lower() in hosts
            and parts.username is None and parts.password is None and port in (None, HTTPS_PORT))


def _decode(data: bytes, max_pixels: int) -> Image.Image:
    image = open_icon(data, LOGO_MAX_BYTES, max_pixels)
    logo = image.convert("RGBA")
    logo.thumbnail((LOGO_SIDE, LOGO_SIDE), Image.LANCZOS)
    return logo


class LogoStore:
    def __init__(self, fetch: CappedFetch, hosts: Collection[str], clock: Clock, schedule: Schedule,
                 on_ready: Callable[[], None] = lambda: None, capacity: int = CAPACITY,
                 max_pixels: int = LOGO_MAX_PIXELS, timeout_s: float = FETCH_TIMEOUT_S) -> None:
        self._fetch = fetch
        self._hosts = frozenset(h.lower() for h in hosts)
        self._clock = clock
        self._schedule = schedule
        self._on_ready = on_ready
        self._capacity = capacity
        self._max_pixels = max_pixels
        self._timeout_s = timeout_s
        self._lock = threading.Lock()
        self._logos: OrderedDict[str, Image.Image] = OrderedDict()
        self._failed: OrderedDict[str, float] = OrderedDict()  # url -> when it may be tried again
        self._pending: set[str] = set()
        self._version = 0

    @property
    def version(self) -> int:
        return self._version

    def get(self, url: str) -> Image.Image | None:
        """The logo if it is cached; otherwise None, with a fetch scheduled unless the URL is refused, already on
        its way, or failed less than NEGATIVE_TTL_S ago."""
        if not isinstance(url, str) or not allowed(url, self._hosts):
            return None
        with self._lock:
            if (logo := self._logos.get(url)) is not None:
                self._logos.move_to_end(url)
                return logo
            if url in self._pending or self._failed.get(url, 0.0) > self._clock.monotonic():
                return None
            self._pending.add(url)
        self._start(url)
        return None

    def _start(self, url: str) -> None:
        coro = self._load(url)
        try:
            self._schedule(coro)
        except Exception:  # noqa: BLE001 - nowhere to run it: treat it as a failed fetch
            coro.close()
            self._failure(url, "could not be scheduled")

    async def _load(self, url: str) -> None:
        try:
            body = await asyncio.wait_for(self._fetch(url, LOGO_MAX_BYTES), self._timeout_s)
            logo = await asyncio.to_thread(_decode, body, self._max_pixels)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - a bad logo must never reach the card
            self._failure(url, type(exc).__name__)
        else:
            with self._lock:
                self._pending.discard(url)
                self._failed.pop(url, None)
                self._logos[url] = logo
                while len(self._logos) > self._capacity:
                    self._logos.popitem(last=False)
                self._version += 1
            self._on_ready()

    def _failure(self, url: str, why: str) -> None:
        _LOGGER.info("team logo not shown: %s", why)  # never the URL: it came from an entity
        with self._lock:
            self._pending.discard(url)
            self._failed[url] = self._clock.monotonic() + NEGATIVE_TTL_S
            self._failed.move_to_end(url)
            while len(self._failed) > 4 * self._capacity:
                self._failed.popitem(last=False)
