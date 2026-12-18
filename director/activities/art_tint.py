"""The accent a cover gives its Now Playing island: one vivid color from the thumbnail, or None.

Pixels with no color to borrow (transparent, near-gray, near-black) are set aside; the rest are bucketed by hue and the
bucket with the most population x saturation wins, if it holds enough of the picture to be the cover's color rather than
a speck. Its mean color is then lifted to read on the island's black. A pure function of the image.
"""

from __future__ import annotations

import colorsys
from collections import defaultdict

from PIL import Image

Rgb = tuple[int, int, int]

HUE_BUCKETS = 12  # 30 degrees each, centred so red sits in the middle of a bucket, not on a seam
MIN_PIXEL_SATURATION = 0.15  # under this a pixel is gray
MIN_PIXEL_VALUE = 0.15  # under this a pixel is black
MIN_OPAQUE_ALPHA = 128
MIN_BUCKET_SHARE = 0.05  # of the opaque pixels: smaller is a speck
TINT_MIN_VALUE = 0.65
TINT_MIN_SATURATION = 0.45
BYTE = 255


def _bucket(hue: int) -> int:
    width = (BYTE + 1) / HUE_BUCKETS
    return int((hue + width / 2) // width) % HUE_BUCKETS


def _lifted(mean: tuple[float, float, float]) -> Rgb:
    h, s, v = colorsys.rgb_to_hsv(*(c / BYTE for c in mean))
    r, g, b = colorsys.hsv_to_rgb(h, max(s, TINT_MIN_SATURATION), max(v, TINT_MIN_VALUE))
    return round(r * BYTE), round(g * BYTE), round(b * BYTE)


def art_tint(image: Image.Image) -> Rgb | None:
    rgba = image.convert("RGBA")
    raw, hsv_raw = rgba.tobytes(), rgba.convert("RGB").convert("HSV").tobytes()
    pixels = [raw[i:i + 4] for i in range(0, len(raw), 4)]
    hsv = [hsv_raw[i:i + 3] for i in range(0, len(hsv_raw), 3)]
    opaque = 0
    buckets: dict[int, list[float]] = defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0.0])  # n, sat, r, g, b
    for (r, g, b, a), (h, s, v) in zip(pixels, hsv):
        if a < MIN_OPAQUE_ALPHA:
            continue
        opaque += 1
        if s / BYTE < MIN_PIXEL_SATURATION or v / BYTE < MIN_PIXEL_VALUE:
            continue
        entry = buckets[_bucket(h)]
        entry[0] += 1
        entry[1] += s / BYTE
        entry[2:] = [entry[2] + r, entry[3] + g, entry[4] + b]
    scored = [(n * (sat / n), index) for index, (n, sat, *_) in buckets.items() if n >= MIN_BUCKET_SHARE * opaque]
    if not scored:
        return None
    n, _, *total = buckets[max(scored)[1]]
    return _lifted((total[0] / n, total[1] / n, total[2] / n))
