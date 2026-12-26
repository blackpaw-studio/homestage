"""Bake the event card's art (director/card/event/assets): the lake at dusk, a sky lantern and its light.

    uv run --frozen --with numpy python scripts/event-assets.py

The seeds are fixed, so a run writes the same art every time. numpy is needed only here: the card itself draws with
Pillow alone.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from director.card.event.assets import COOL, EMBER, GLOW, LANTERN, WARM  # noqa: E402
from director.card.event.geometry import CENTRE, HORIZON, NAME_BASE, QUARTER, SIDE  # noqa: E402

OUT = ROOT / "director" / "card" / "event" / "assets"
LANTERN_H = 360
GLOW_SIDE = 320  # as large as the nearest lantern's light is ever drawn
NAME_MID = NAME_BASE - 100
_rng = np.random.default_rng(7)
# One luma-only grain field with a triangular spread, so slow gradients never band. It does not move, so it costs the
# encoder nothing after a keyframe.
GRAIN = _rng.random((SIDE, SIDE, 1)) + _rng.random((SIDE, SIDE, 1)) - 1


def rgb(hex_color: str) -> tuple[int, int, int]:
    return int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)


def dithered(pixels: np.ndarray, grain: float) -> Image.Image:
    return Image.fromarray(np.clip(pixels + GRAIN * grain + 0.5, 0, 255).astype("uint8"))


def smoothstep(a: float, b: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def vertical(stops: list[tuple[float, str]], y: np.ndarray) -> np.ndarray:
    """(position, colour) stops down the frame, mixed in linear light."""
    at = [s[0] for s in stops]
    linear = (np.array([rgb(s[1]) for s in stops]) / 255) ** 2.2
    return np.stack([np.interp(y, at, linear[:, i]) for i in range(3)], -1) ** (1 / 2.2) * 255


def ridge(x: np.ndarray, seed: int, base: float, height: float) -> np.ndarray:
    """The skyline of one range of hills."""
    r = np.random.default_rng(seed)
    y = np.zeros_like(x)
    for k in range(1, 9):
        y += np.sin(x * k * 2.3 + r.uniform(0, 6.3)) * r.uniform(.5, 1) / k ** 1.25
    return base - height * (y - y.min()) / (y.max() - y.min())


def stars(img: np.ndarray, px: np.ndarray, py: np.ndarray) -> np.ndarray:
    r, out = np.random.default_rng(12), img.copy()
    for _ in range(46):
        sx, sy = r.uniform(0, SIDE), r.uniform(0, 460)
        radius, light = r.uniform(1.0, 1.9), r.uniform(20, 95) * (1 - sy / 560)
        x0, y0 = int(max(sx - 8, 0)), int(max(sy - 8, 0))
        near = np.s_[y0:y0 + 17, x0:x0 + 17]
        out[near] += (light * np.exp(-((px[near] - sx) ** 2 + (py[near] - sy) ** 2) / (2 * radius ** 2)))[..., None]
    return out


def lake(warm: bool) -> Image.Image:
    """One plate of sky, hills and water. The two differ only in how much ember is left in the sky."""
    y, x = np.mgrid[0:SIDE, 0:SIDE] / (SIDE - 1)
    px, py = x * (SIDE - 1), y * (SIDE - 1)
    low, lowest = ("#755c4b", "#c27a4c") if warm else ("#3d504f", "#6a5a4e")
    lit = vertical([(0, "#06121d"), (.30, "#0b2533"), (.50, "#143b48"), (.61, "#2c4f55"), (.68, low), (.75, lowest)], y)
    side = np.exp(-((x - (.70 if warm else .25)) / .42) ** 2)[..., None]
    base = vertical([(0, "#06121d"), (.30, "#0b2533"), (.55, "#123642"), (.76, "#24454c")], y)
    sky = base + (lit - base) * (.25 + .75 * side)
    img = stars(sky, px, py)
    # each range is paler and warmer the further away it is
    for seed, foot, height, col, haze in ((2, 806, 52, "#2b4449", .8), (9, 813, 38, "#172f37", .35),
                                          (14, 819, 20, "#0b1d26", .35)):
        top = ridge(x[0], seed, foot, height)[None, :]
        cover = smoothstep(-1.2, 1.2, py - top)[..., None]
        depth = np.clip((py - top) / 70, 0, 1)[..., None]
        hill = np.array(rgb(col), float) + np.array([70, 58, 48.]) * (.55 if warm else .3) * side * depth * haze
        img = img * (1 - cover) + hill * cover
    # the water is the sky turned over and darkened
    w = np.clip((py - HORIZON) / (SIDE - HORIZON), 0, 1)
    source = np.clip(HORIZON - 58 - (py - HORIZON) * 1.5, 0, SIDE - 1).astype(int)
    img = np.where((py >= HORIZON)[..., None], sky[source[:, 0]] * (.70 - .34 * w[..., None]), img)
    img = img * (1 - .35 * np.exp(-((py - HORIZON) / 5) ** 2)[..., None])  # the shore's line
    # a quiet pool of shade behind the name keeps passing lanterns from eating it
    shade = np.exp(-((py - NAME_MID) / 130) ** 4 - ((px - CENTRE) / 560) ** 6)[..., None]
    return dithered(img * (1 - .20 * shade), 1.6)


def lantern(h: int) -> Image.Image:
    """Rice paper lit from below by its own flame. The colour carries on past the edge, so scaling never darkens it."""
    w = round(h * .80)
    y, x = np.mgrid[0:h, 0:w].astype(float)
    v, u = y / (h - 1), (x - (w - 1) / 2) / (w / 2)
    dome = .97 * np.sqrt(np.clip(1 - (np.clip(.36 - v, 0, 1) / .36) ** 2.3, 0, 1))
    half = np.where(v < .36, dome, .97 - .34 * np.clip((v - .36) / .64, 0, 1) ** 1.35)
    mask = np.clip((half - np.abs(u)) * w / 2 + .5, 0, 1) * np.clip((h - 2 - y), 0, 1)
    across = np.clip(np.abs(u) / np.maximum(half, 1e-3), 0, 1)
    flame = np.exp(-(((v - .90) / .30) ** 2 + (u / .52) ** 2))
    body = .30 + .42 * np.clip(v, 0, 1) ** 1.2 + .62 * flame - .26 * across ** 3
    body = body - .06 * np.cos(np.arcsin(across) * np.sign(u) * 5) ** 24  # the ribs
    body = np.where(v > .955, body * .55, body)  # the hoop
    stops = np.array([rgb(c) for c in ("#7a2410", "#c9501d", "#f08a32", "#ffc163", "#fff0c4", "#fffbea")], float)
    at = np.linspace(0, 1.22, len(stops))
    colour = np.stack([np.interp(body, at, stops[:, i]) for i in range(3)], -1)
    return Image.fromarray(np.dstack([np.clip(colour, 0, 255), mask * 255]).astype("uint8"))


def falloff(n: int, power: float) -> np.ndarray:
    y, x = np.mgrid[0:n, 0:n] / (n - 1) * 2 - 1
    return np.clip(1 - np.hypot(x, y), 0, 1) ** power


def glow(n: int) -> Image.Image:
    """A wide amber haze with a brighter heart."""
    light = falloff(n, 2.6)[..., None] * np.array([150, 70, 22]) + falloff(n, 7)[..., None] * np.array([92, 52, 20])
    return Image.fromarray(np.clip(light + 0.5, 0, 255).astype("uint8"))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    art = {COOL: lake(False), WARM: lake(True), LANTERN: lantern(LANTERN_H), GLOW: glow(GLOW_SIDE),
           EMBER: Image.fromarray((falloff(QUARTER * 2, 1.1) * 255).astype("uint8"))}
    for name, image in art.items():
        image.save(OUT / name, optimize=True)
        print(f"{name:12} {image.mode:5} {image.size} {(OUT / name).stat().st_size / 1e6:.2f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
