"""App Store icons by bundle id, from the iTunes Search API, cached on disk.

`GET https://itunes.apple.com/lookup?bundleId=<id>&country=<cc>` answers with the app's
`artworkUrl512`; it is fetched only when it is https on a host under mzstatic.com. Both reads
are capped (JSON 256 KiB, image 2 MiB), time out, and never follow a redirect. The image is
decoded under the artwork pixel cap and stored as a 512 px PNG.

Layout: `<root>/<country>/<bundle id>.json` records the last lookup (hit, miss or error, and
when); `<bundle id>.png` is the icon of the last hit. Hits are trusted for 30 days, misses and
errors for a day; a failed refresh keeps the old icon. At most `max_entries` records are kept,
oldest out first. Nothing here runs at render time except `icon()` and `needs_fetch()`, which
only read the disk.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import urlencode, urlsplit

from PIL import Image

from director.app_icons import valid_bundle_id
from director.app_icons.fetch import CappedFetch, FetchFailed
from director.app_icons.image import BadIcon, load_png, open_icon, to_square_png
from director.atomic import atomic_write_bytes
from director.clock import Clock

_LOGGER = logging.getLogger(__name__)

LOOKUP_URL = "https://itunes.apple.com/lookup"
ARTWORK_HOST = "mzstatic.com"
MAX_JSON_BYTES = 256 * 1024
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_URL_LENGTH = 2048
HIT_TTL_S = 30 * 24 * 3600
MISS_TTL_S = 24 * 3600
LOOKUP_TIMEOUT_S = 20.0  # the whole lookup: JSON and image
MAX_ENTRIES = 256
COUNTRY = re.compile(r"^[a-z]{2}$")

Status = Literal["hit", "miss", "error"]


@dataclass(frozen=True)
class _Record:
    status: Status
    at: float  # wall-clock epoch seconds


class ItunesLookup:
    def __init__(self, fetch: CappedFetch, clock: Clock, root: Path, country: Callable[[], str], *,
                 timeout_s: float = LOOKUP_TIMEOUT_S, max_entries: int = MAX_ENTRIES) -> None:
        self._fetch = fetch
        self._clock = clock
        self._root = Path(root)
        self._country = country
        self._timeout_s = timeout_s
        self._max_entries = max_entries

    # ---- reading (sync, disk only) ------------------------------------------------------------

    def country(self) -> str:
        return self._country()

    def cached(self, bundle_id: str) -> bool:
        paths = self._paths(bundle_id)
        return paths is not None and paths[1].is_file()

    def png(self, bundle_id: str) -> bytes | None:
        paths = self._paths(bundle_id)
        if paths is None:
            return None
        try:
            return paths[1].read_bytes()
        except OSError:
            return None

    def icon(self, bundle_id: str) -> Image.Image | None:
        """The cached icon for the current storefront, fresh or stale; None if there is none."""
        paths = self._paths(bundle_id)
        if paths is None:
            return None
        try:
            return load_png(paths[1].read_bytes())
        except OSError:
            return None

    def needs_fetch(self, bundle_id: str) -> bool:
        """Whether a lookup is due: no record, a damaged one, or one past its time to live."""
        paths = self._paths(bundle_id)
        if paths is None:
            return False
        record = _read_record(paths[0])
        if record is None:
            return True
        age = self._clock.now().timestamp() - record.at
        return not 0 <= age < (HIT_TTL_S if record.status == "hit" else MISS_TTL_S)

    # ---- fetching -------------------------------------------------------------------------------

    async def fetch(self, bundle_id: str) -> None:
        """Look the app up and record the outcome. Never raises for a network or data problem.
        Decoding and the cache writes run off the event loop."""
        paths = self._paths(bundle_id)
        if paths is None:
            return
        country = self._country()
        try:
            async with asyncio.timeout(self._timeout_s):
                png = await self._look_up(bundle_id, country)
        except (FetchFailed, BadIcon, TimeoutError, OSError, ValueError, RecursionError) as exc:
            _LOGGER.info("app icon lookup for %s failed: %s", bundle_id, _why(exc))
            await self._record(paths, "error")
            return
        if png is None:
            await self._record(paths, "miss")
            return
        try:
            await asyncio.to_thread(atomic_write_bytes, paths[1], png)
        except OSError as exc:
            _LOGGER.warning("could not cache the app icon for %s: %s", bundle_id, type(exc).__name__)
            return
        await self._record(paths, "hit")

    async def _look_up(self, bundle_id: str, country: str) -> bytes | None:
        url = f"{LOOKUP_URL}?{urlencode({'bundleId': bundle_id, 'country': country})}"
        art = _artwork_url(json.loads(await self._fetch(url, MAX_JSON_BYTES)), bundle_id)
        if art is None:
            return None
        body = await self._fetch(art, MAX_IMAGE_BYTES)
        return await asyncio.to_thread(_decode, body)

    # ---- files ----------------------------------------------------------------------------------

    def _paths(self, bundle_id: str) -> tuple[Path, Path] | None:
        """(record, png) for the current storefront; None for a bad bundle id or country."""
        country = self._country()
        if not valid_bundle_id(bundle_id) or not isinstance(country, str) or not COUNTRY.fullmatch(country):
            return None
        folder = self._root / country
        return folder / f"{bundle_id}.json", folder / f"{bundle_id}.png"

    async def _record(self, paths: tuple[Path, Path], status: Status) -> None:
        body = json.dumps({"status": status, "at": self._clock.now().timestamp()}).encode()
        try:
            await asyncio.to_thread(self._write_record, paths[0], body)
        except OSError as exc:
            _LOGGER.warning("could not record an app icon lookup: %s", type(exc).__name__)

    def _write_record(self, path: Path, body: bytes) -> None:
        atomic_write_bytes(path, body)
        self._prune()

    def _prune(self) -> None:
        records = []
        for path in self._root.glob("*/*.json"):
            try:
                records.append((path.stat().st_mtime_ns, path))
            except OSError:
                continue
        records.sort()
        for _, path in records[: max(0, len(records) - self._max_entries)]:
            path.unlink(missing_ok=True)
            path.with_suffix(".png").unlink(missing_ok=True)


def _decode(body: bytes) -> bytes:
    """The fetched image to the cached PNG (CPU-bound: runs in a worker thread). Raises BadIcon."""
    return to_square_png(open_icon(body, MAX_IMAGE_BYTES))


def _read_record(path: Path) -> _Record | None:
    try:
        raw = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    status, at = raw.get("status"), raw.get("at")
    if status not in ("hit", "miss", "error") or not isinstance(at, (int, float)) or isinstance(at, bool):
        return None
    return _Record(status, float(at))


def _artwork_url(payload: object, bundle_id: str) -> str | None:
    """The first matching result's artworkUrl512, if it is https on mzstatic.com."""
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        return None
    for result in results:
        if not isinstance(result, dict) or result.get("bundleId", bundle_id) != bundle_id:
            continue
        url = result.get("artworkUrl512")
        return url if isinstance(url, str) and allowed_artwork_url(url) else None
    return None


def allowed_artwork_url(url: str) -> bool:
    if len(url) > MAX_URL_LENGTH:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (parts.scheme == "https" and port is None and parts.username is None and parts.password is None
            and (host == ARTWORK_HOST or host.endswith("." + ARTWORK_HOST)))


def _why(exc: BaseException) -> str:
    if isinstance(exc, (FetchFailed, BadIcon)):
        return str(exc)
    return type(exc).__name__
