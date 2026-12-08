"""Per-app icons uploaded in Settings: `<data>/app-icons/uploads/<bundle id>.png` (directory 0700).

An upload is PNG or JPEG as Pillow reads the bytes (SVG, GIF, WebP and anything else are
refused), at most 1 MiB, 64 to 2048 px a side, with its pixel count checked before any decode.
It is centre-cropped to a square and re-encoded as a 512 px PNG, which drops every metadata
chunk, then written atomically. The path comes only from a validated bundle id.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from director.app_icons import valid_bundle_id
from director.app_icons.image import BadIcon, load_png, open_icon, to_square_png
from director.atomic import atomic_write_bytes

_LOGGER = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 1024 * 1024
MIN_SIDE, MAX_SIDE = 64, 2048
DIR_MODE = 0o700


@dataclass(frozen=True)
class ProcessedIcon:
    """A 512 px PNG made by process_upload: the only thing store() writes."""

    png: bytes


def process_upload(data: bytes) -> ProcessedIcon:
    """Untrusted upload bytes to the PNG to store. CPU-bound: run it off the event loop. Raises BadIcon."""
    image = open_icon(data, MAX_UPLOAD_BYTES, max_pixels=MAX_SIDE * MAX_SIDE)
    if not (MIN_SIDE <= image.width <= MAX_SIDE and MIN_SIDE <= image.height <= MAX_SIDE):
        raise BadIcon("bad_size")
    return ProcessedIcon(to_square_png(image))


class IconUploads:
    def __init__(self, root: Path) -> None:
        self._root = Path(root)

    def save(self, bundle_id: str, data: bytes) -> None:
        """Process and store `data` as the app's icon. Raises ValueError for a bad bundle id, BadIcon for a bad image."""
        if self._path(bundle_id) is None:
            raise ValueError("bad_bundle_id")
        self.store(bundle_id, process_upload(data))

    def store(self, bundle_id: str, icon: ProcessedIcon) -> None:
        """Write a processed icon atomically (blocking I/O: run it off the event loop). Raises ValueError."""
        if not isinstance(icon, ProcessedIcon):
            raise TypeError("store() takes a ProcessedIcon from process_upload()")
        path = self._path(bundle_id)
        if path is None:
            raise ValueError("bad_bundle_id")
        self._root.mkdir(parents=True, exist_ok=True, mode=DIR_MODE)
        os.chmod(self._root, DIR_MODE)
        atomic_write_bytes(path, icon.png)

    def has(self, bundle_id: str) -> bool:
        path = self._path(bundle_id)
        return path is not None and path.is_file()

    def png(self, bundle_id: str) -> bytes | None:
        path = self._path(bundle_id)
        if path is None:
            return None
        try:
            return path.read_bytes()
        except OSError:
            return None

    def load(self, bundle_id: str) -> Image.Image | None:
        data = self.png(bundle_id)
        return None if data is None else load_png(data)

    def delete(self, bundle_id: str) -> bool:
        """Remove the app's upload; whether there was one."""
        path = self._path(bundle_id)
        if path is None:
            return False
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        return True

    def bundles(self) -> frozenset[str]:
        if not self._root.is_dir():
            return frozenset()
        return frozenset(p.stem for p in self._root.glob("*.png") if valid_bundle_id(p.stem))

    def _path(self, bundle_id: str) -> Path | None:
        return self._root / f"{bundle_id}.png" if valid_bundle_id(bundle_id) else None
