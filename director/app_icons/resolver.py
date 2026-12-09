"""Which icon an app shows: its upload, else its cached iTunes icon, else none (the card draws a monogram).

`icon_for` runs at render time, so it never awaits and never touches the network: it reads
memory, else the disk, and queues a prefetch when the lookup cache is due. Prefetches run one
at a time in a spawned worker and are de-duplicated; they are also queued for the apps the
Apple TVs have reported at startup, when an app is first seen playing, and when the storefront
changes. Decoded icons are kept in a small LRU and re-read from disk every RECHECK_S.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Callable, Coroutine, Iterable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from PIL import Image

from director.app_icons import upload_only, valid_bundle_id
from director.app_icons.uploads import IconUploads, process_upload
from director.clock import Clock

_LOGGER = logging.getLogger(__name__)

MEMORY_ICONS = 16  # decoded 512 px icons held in memory (about 0.8 MB each)
MAX_PENDING = 128  # queued lookups; more are dropped until the queue drains
RECHECK_S = 3600.0

Spawn = Callable[[Coroutine[Any, Any, None]], object]
Source = Literal["upload", "itunes"]


class LookupLike(Protocol):
    def country(self) -> str: ...

    def icon(self, bundle_id: str) -> Image.Image | None: ...

    def cached(self, bundle_id: str) -> bool: ...

    def png(self, bundle_id: str) -> bytes | None: ...

    def needs_fetch(self, bundle_id: str) -> bool: ...

    async def fetch(self, bundle_id: str) -> None: ...


@dataclass(frozen=True)
class _Entry:
    image: Image.Image | None  # shared with renderers: never modified
    checked_at: float  # monotonic


class IconResolver:
    def __init__(self, uploads: IconUploads, lookup: LookupLike, spawn: Spawn, clock: Clock,
                 known_apps: Callable[[], Iterable[str]] = tuple) -> None:
        self._uploads = uploads
        self._lookup = lookup
        self._spawn = spawn
        self._clock = clock
        self._known_apps = known_apps
        self._memory: OrderedDict[tuple[str, str], _Entry] = OrderedDict()  # (country, bundle id)
        self._pending: dict[tuple[str, str], None] = {}  # (storefront, bundle id), insertion-ordered
        self._running = False
        self._country = lookup.country()

    # ---- render side (sync) -----------------------------------------------------------------------

    def icon_for(self, bundle_id: str | None) -> Image.Image | None:
        """The app's icon from memory or disk; None while there is none (a due lookup is queued)."""
        if not valid_bundle_id(bundle_id):
            return None
        key, now = (self._lookup.country(), bundle_id), self._clock.monotonic()
        entry = self._memory.get(key)
        if entry is not None and now - entry.checked_at < RECHECK_S:
            self._memory.move_to_end(key)
            return entry.image
        image = self._uploads.load(bundle_id)
        if image is None and not upload_only(bundle_id):
            image = self._lookup.icon(bundle_id)
            if self._lookup.needs_fetch(bundle_id):
                self.prefetch([bundle_id])
        self._memory[key] = _Entry(image, now)
        self._memory.move_to_end(key)
        while len(self._memory) > MEMORY_ICONS:
            self._memory.popitem(last=False)
        return image

    # ---- the API's side ---------------------------------------------------------------------------

    def source(self, bundle_id: str) -> Source | None:
        if self._uploads.has(bundle_id):
            return "upload"
        if not valid_bundle_id(bundle_id) or upload_only(bundle_id):
            return None
        return "itunes" if self._lookup.cached(bundle_id) else None

    def png(self, bundle_id: str) -> bytes | None:
        """The shown icon's stored PNG (upload first)."""
        if not valid_bundle_id(bundle_id):
            return None
        return self._uploads.png(bundle_id) or self._lookup.png(bundle_id)

    async def upload(self, bundle_id: str, data: bytes) -> None:
        """Decode and store an upload off the event loop (raises ValueError, BadIcon or OSError)."""
        if not valid_bundle_id(bundle_id):
            raise ValueError("bad_bundle_id")
        icon = await asyncio.to_thread(process_upload, data)
        await asyncio.to_thread(self._uploads.store, bundle_id, icon)
        self._forget(bundle_id)

    def remove(self, bundle_id: str) -> bool:
        removed = self._uploads.delete(bundle_id)
        self._forget(bundle_id)
        if removed:
            self.prefetch([bundle_id])  # the lookup shows again; fetch it if it is due
        return removed

    def uploaded(self) -> frozenset[str]:
        return self._uploads.bundles()

    # ---- prefetching ------------------------------------------------------------------------------

    def start(self) -> None:
        self.prefetch(self._known_apps())

    def settings_saved(self) -> None:
        """After any settings save: a new storefront drops memory and refetches the known apps."""
        country = self._lookup.country()
        if country == self._country:
            return
        self._country = country
        self._memory.clear()
        self.prefetch(self._known_apps())

    def prefetch(self, bundle_ids: Iterable[str | None]) -> None:
        """Queue lookups for the current storefront; one already queued or running for it is not repeated."""
        country = self._lookup.country()
        for bundle_id in bundle_ids:
            if len(self._pending) >= MAX_PENDING:
                break
            if valid_bundle_id(bundle_id) and not upload_only(bundle_id):
                self._pending.setdefault((country, bundle_id), None)
        if self._pending and not self._running:
            self._running = True
            self._spawn(self._drain())

    async def _drain(self) -> None:
        try:
            while self._pending:
                key = next(iter(self._pending))
                bundle_id = key[1]
                try:
                    # a storefront change since queueing is fine: the lookup reads the current one, and
                    # the change queued its own (storefront, bundle id) entry
                    if not self._uploads.has(bundle_id) and self._lookup.needs_fetch(bundle_id):
                        await self._lookup.fetch(bundle_id)
                except Exception as exc:  # noqa: BLE001 - one app's failure must not stop the queue
                    _LOGGER.warning("app icon prefetch for %s failed: %s", bundle_id, type(exc).__name__)
                finally:
                    self._pending.pop(key, None)
                    self._forget(bundle_id)
        finally:
            self._running = False

    def _forget(self, bundle_id: str) -> None:
        for key in [k for k in self._memory if k[1] == bundle_id]:
            del self._memory[key]

    # ---- introspection for tests ------------------------------------------------------------------

    def memory_size(self) -> int:
        return len(self._memory)

    def pending(self) -> int:
        return len(self._pending)


class TaskSpawner:
    """`spawn` for the resolver: keeps each task referenced until done; close() cancels the rest."""

    def __init__(self) -> None:
        self._tasks: set[asyncio.Task] = set()

    def spawn(self, coro: Coroutine[Any, Any, None]) -> asyncio.Task:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def close(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
