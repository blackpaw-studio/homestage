"""Untrusted icon bytes to a 512 px square PNG: PNG or JPEG only, pixel-capped before decoding."""

from __future__ import annotations

import io
import logging
import warnings

from PIL import Image

from director.now_playing import MAX_ARTWORK_PIXELS

_LOGGER = logging.getLogger(__name__)

ICON_SIDE = 512
FORMATS = ("PNG", "JPEG")  # judged by Pillow from the bytes, never by a name or a content type
MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")  # only picks the error code: Pillow still decides


class BadIcon(ValueError):
    """The bytes are not a usable icon. `code` is the API's error code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def open_icon(data: bytes, max_bytes: int, max_pixels: int = MAX_ARTWORK_PIXELS) -> Image.Image:
    """The image header-parsed, not yet decoded. Raises BadIcon: too_large, unsupported_type (neither PNG
    nor JPEG), bad_size (over `max_pixels`, bombs included) or bad_image (a PNG or JPEG that won't parse)."""
    if len(data) > max_bytes:
        raise BadIcon("too_large")
    if data and not data.startswith(MAGIC):
        raise BadIcon("unsupported_type")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(data), formats=FORMATS)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise BadIcon("bad_size") from None
    except Exception:  # noqa: BLE001 - any parser failure
        raise BadIcon("bad_image") from None
    if image.width * image.height > max_pixels:
        raise BadIcon("bad_size")
    return image


def to_square_png(image: Image.Image) -> bytes:
    """Centre-crop to a square, decode, scale to ICON_SIDE and re-encode as RGB PNG (drops all metadata)."""
    try:
        if image.format == "JPEG":
            image.draft("RGB", (ICON_SIDE, ICON_SIDE))  # a cheaper decode, never below the target size
        rgba = image.convert("RGBA")
        side = min(rgba.width, rgba.height)
        x, y = (rgba.width - side) // 2, (rgba.height - side) // 2
        square = rgba.crop((x, y, x + side, y + side)).resize((ICON_SIDE, ICON_SIDE), Image.LANCZOS)
        flat = Image.new("RGB", square.size, (0, 0, 0))
        flat.paste(square, mask=square.getchannel("A"))
        out = io.BytesIO()
        flat.save(out, "PNG", optimize=True)
        return out.getvalue()
    except Exception as exc:  # noqa: BLE001 - a truncated or corrupt body fails here, at decode
        _LOGGER.info("icon could not be decoded: %s", type(exc).__name__)
        raise BadIcon("bad_image") from None


def load_png(data: bytes) -> Image.Image | None:
    """A cached icon (written by us) back to RGB; None if the file is damaged."""
    try:
        image = open_icon(data, max_bytes=8 * 1024 * 1024)
        if image.size != (ICON_SIDE, ICON_SIDE):
            return None
        return image.convert("RGB")
    except (BadIcon, OSError, ValueError):
        return None
