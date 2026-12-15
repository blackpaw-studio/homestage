"""Map tiles for info cards: fetched over HTTP, kept in a bounded on-disk cache.

Layout: `<root>/<digest>/<z>/<x>/<y>.png`, where the digest hashes the template plus, for
a keyed template, a short hash of the resolved key. Providers never mix, a placeholder
tile served for a wrong key never survives the key being fixed, and the key itself never
appears in a path. The total stays under `max_bytes` with least-recently-used eviction (file mtimes
carry the order across restarts); a small in-memory LRU holds decoded tiles. A failed
tile is blank (None), is not written, and is not refetched for a minute. Log lines
redact the key (director.redact.redact_tile_url).

`cached` is also called from render threads, so the memory and disk LRU bookkeeping is behind one lock for every
caller. File reads, decodes, writes, unlinks and mtime stamps run outside it. Fetching (`get`) stays on the loop.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import threading
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from pathlib import Path

import aiohttp
from PIL import Image

from director.clock import Clock
from director.ha_image import decode_image
from director.map_tiles import KEY, tile_url
from director.redact import redact_tile_url

_LOGGER = logging.getLogger(__name__)

MAX_CACHE_BYTES = 64 * 1024 * 1024
MEMORY_TILES = 64
MAX_TILE_BYTES = 1024 * 1024
FETCH_TIMEOUT_S = 5.0
MAX_CONCURRENT_FETCHES = 4
RETRY_AFTER_S = 60.0
USER_AGENT = "HomeViewDirector/{version}"

Fetch = Callable[[str], Awaitable[bytes]]
TileKey = tuple[str, int, int, int]  # (template digest, z, x, y)


class TileFetchFailed(Exception):
    """A tile could not be fetched. The message may hold the URL: never log it."""


def cache_digest(template: str, api_key: str | None) -> str:
    """The directory for a template and key: one-way, so the key can't be read back from it."""
    key_tag = hashlib.sha256((api_key or "").encode()).hexdigest()[:8] if KEY in template else ""
    return hashlib.sha256(f"{template}\0{key_tag}".encode()).hexdigest()[:16]


class TileCache:
    def __init__(self, root: str | Path, fetch: Fetch, clock: Clock, max_bytes: int = MAX_CACHE_BYTES,
                 memory_tiles: int = MEMORY_TILES) -> None:
        self._root = Path(root)
        self._fetch = fetch
        self._clock = clock
        self._max_bytes = max_bytes
        self._memory_tiles = memory_tiles
        self._memory: OrderedDict[TileKey, Image.Image] = OrderedDict()
        self._failed: dict[TileKey, float] = {}  # tile -> monotonic time of the failure
        self._inflight: dict[TileKey, asyncio.Future[Image.Image | None]] = {}
        self._fetches = asyncio.Semaphore(MAX_CONCURRENT_FETCHES)
        self._lock = threading.Lock()  # guards _memory and _disk
        self._disk: OrderedDict[Path, int] = self._scan()  # oldest first

    # ---- reading --------------------------------------------------------------------------------

    def cached(self, template: str, z: int, x: int, y: int, api_key: str | None) -> Image.Image | None:
        """The tile from memory or disk, without touching the network; None if not cached."""
        key = (cache_digest(template, api_key), z, x, y)
        path = self._path(key)
        with self._lock:
            hit = self._memory.get(key)
            if hit is not None:
                self._memory.move_to_end(key)
            on_disk = self._mark_used(path)
        if hit is not None:
            if on_disk:
                self._stamp(path)
            return hit
        if not on_disk:
            return None
        image = decode_image(_read(path))
        if image is None:  # a corrupt file: drop it and fetch again later
            self._remove(path)
            return None
        self._touch(path)
        self._remember(key, image)
        return image

    async def get(self, template: str, z: int, x: int, y: int, api_key: str | None) -> Image.Image | None:
        """The tile, fetching it if needed; None (blank) on failure or within a minute of one."""
        image = self.cached(template, z, x, y, api_key)
        if image is not None:
            return image
        key = (cache_digest(template, api_key), z, x, y)
        failed_at = self._failed.get(key)
        if failed_at is not None and self._clock.monotonic() - failed_at < RETRY_AFTER_S:
            return None
        pending = self._inflight.get(key)
        if pending is None:
            pending = asyncio.ensure_future(self._load(key, tile_url(template, z, x, y, api_key), api_key))
            self._inflight[key] = pending
            pending.add_done_callback(lambda _: self._inflight.pop(key, None))
        return await asyncio.shield(pending)

    async def _load(self, key: TileKey, url: str, api_key: str | None) -> Image.Image | None:
        async with self._fetches:
            try:
                body = await self._fetch(url)
            except (TileFetchFailed, aiohttp.ClientError, OSError, asyncio.TimeoutError) as exc:
                return self._failure(key, url, api_key, type(exc).__name__)
        image = decode_image(body)
        if image is None:
            return self._failure(key, url, api_key, "not an image")
        self._failed.pop(key, None)
        self._store(key, body)
        self._remember(key, image)
        return image

    def _failure(self, key: TileKey, url: str, api_key: str | None, why: str) -> None:
        self._failed[key] = self._clock.monotonic()
        _LOGGER.warning("map tile %s failed: %s", redact_tile_url(url, api_key), why)
        return None

    # ---- storage --------------------------------------------------------------------------------

    def _path(self, key: TileKey) -> Path:
        digest, z, x, y = key
        return self._root / digest / str(z) / str(x) / f"{y}.png"

    def _scan(self) -> OrderedDict[Path, int]:
        files = []
        if self._root.is_dir():
            for path in self._root.rglob("*.png"):
                try:
                    st = path.stat()
                except OSError:
                    continue
                files.append((st.st_mtime, path, st.st_size))
        return OrderedDict((path, size) for _, path, size in sorted(files))

    def _store(self, key: TileKey, body: bytes) -> None:
        path = self._path(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(body)
            os.replace(tmp, path)
        except OSError as exc:
            _LOGGER.warning("could not cache a map tile: %s", type(exc).__name__)
            return
        with self._lock:
            self._disk.pop(path, None)
            self._disk[path] = len(body)
            victims = self._evict_locked()
        self._stamp(path)
        for victim in victims:
            _unlink(victim)

    def _touch(self, path: Path) -> None:
        with self._lock:
            known = self._mark_used(path)
        if known:
            self._stamp(path)

    def _mark_used(self, path: Path) -> bool:
        """Under the lock: move a known file to the recent end of the disk LRU. False if it isn't on disk."""
        if path not in self._disk:
            return False
        self._disk.move_to_end(path)
        return True

    def _stamp(self, path: Path) -> None:
        stamp = self._clock.now().timestamp()
        try:
            os.utime(path, (stamp, stamp))
        except OSError:
            pass

    def _evict_locked(self) -> list[Path]:
        """Under the lock: drop least-recently-used files from the books until the total fits. Returns them, for
        the caller to unlink outside the lock."""
        victims: list[Path] = []
        total = sum(self._disk.values())
        while total > self._max_bytes and len(self._disk) > 1:
            oldest = next(iter(self._disk))
            total -= self._disk[oldest]
            self._forget_locked(oldest)
            victims.append(oldest)
        return victims

    def _forget_locked(self, path: Path) -> None:
        self._disk.pop(path, None)
        rel = path.relative_to(self._root).parts
        self._memory.pop((rel[0], int(rel[1]), int(rel[2]), int(Path(rel[3]).stem)), None)

    def _remove(self, path: Path) -> None:
        with self._lock:
            self._forget_locked(path)
        _unlink(path)

    def _remember(self, key: TileKey, image: Image.Image) -> None:
        if self._memory_tiles <= 0:
            return
        with self._lock:
            self._memory[key] = image
            self._memory.move_to_end(key)
            while len(self._memory) > self._memory_tiles:
                self._memory.popitem(last=False)


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        return b""


def http_fetch(session: aiohttp.ClientSession, version: str) -> Fetch:
    """The real fetch: a generic User-Agent and nothing else that identifies anyone."""
    headers = {"User-Agent": USER_AGENT.format(version=version)}

    async def fetch(url: str) -> bytes:
        try:
            async with session.get(url, headers=headers,
                                   timeout=aiohttp.ClientTimeout(total=FETCH_TIMEOUT_S)) as resp:
                if resp.status != 200:
                    raise TileFetchFailed(f"HTTP {resp.status}")
                return await _read_to_end(resp.content, MAX_TILE_BYTES)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise TileFetchFailed(type(exc).__name__) from None

    return fetch


async def _read_to_end(content: aiohttp.StreamReader, limit: int) -> bytes:
    """The whole body, however it is fragmented; raises once it passes `limit` bytes."""
    chunks, total = [], 0
    async for chunk in content.iter_chunked(64 * 1024):
        total += len(chunk)
        if total > limit:
            raise TileFetchFailed("tile too large")
        chunks.append(chunk)
    return b"".join(chunks)
