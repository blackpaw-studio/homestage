"""Write the synthetic printer-chamber camera frames the snapshot-card baselines use.

    uv run --frozen python scripts/chamber-fixture.py [OUT_DIR]   # default tests/fixtures

Three lightings (normal, dark, bright) of a drawn 3D-printer chamber: walls, a textured build plate,
a half-printed box and a toolhead. Pillow only, no photographs. The noise is a seeded
`random.Random`, not `Image.effect_noise`, so the same Pillow draws the same pixels every time and
the PNGs can be committed and pinned. Output is 960x540 (the drawing is made at 1920x1080).
"""

from __future__ import annotations

import math
import random
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT_SIZE = (960, 540)
PART_FILL = 0.38  # how far up the box the print has got
CAM_W, CAM_H, SS = 1920, 1080, 2
UNIFORM_SD = 256 / math.sqrt(12)  # the standard deviation of a uniform byte


def _noise(size: tuple[int, int], sd: float, seed: int) -> Image.Image:
    """Deterministic grey noise centred on 128 with standard deviation `sd` (an "L" image)."""
    raw = Image.frombytes("L", size, random.Random(seed).randbytes(size[0] * size[1]))
    return raw.point(lambda v: max(0, min(255, round(128 + (v - 128) * sd / UNIFORM_SD))))


LIGHTS = {  # part, plate, wall, LED gain, ambient, bloom
    "normal": dict(part=(214, 112, 46), plate=(112, 92, 58), wall=(30, 31, 35), led=1.0, amb=0.55, bloom=0.10),
    "dark": dict(part=(58, 60, 66), plate=(70, 58, 38), wall=(16, 17, 20), led=0.35, amb=0.30, bloom=0.0),
    "bright": dict(part=(236, 232, 222), plate=(196, 170, 120), wall=(120, 122, 128), led=1.35, amb=0.95,
                   bloom=0.30),
}


def _s(pts):
    return [(x * SS, y * SS) for x, y in pts]


def _shade(c, f):
    return tuple(max(0, min(255, round(v * f))) for v in c)


def _blob(size, cx, cy, rx, ry, peak):
    """An L image with a soft elliptical highlight (peak 0..255) centred at (cx, cy)."""
    g = ImageChops.invert(Image.radial_gradient("L")).resize((int(rx * 2), int(ry * 2)), Image.BICUBIC)
    g = g.point(lambda v: round(v * peak / 255))
    out = Image.new("L", size, 0)
    out.paste(g, (int(cx - rx), int(cy - ry)))
    return out


def chamber(light: str) -> Image.Image:
    p = LIGHTS[light]
    w, h = CAM_W * SS, CAM_H * SS
    img = Image.new("RGB", (w, h), _shade(p["wall"], 0.7))
    d = ImageDraw.Draw(img)
    # back wall and side walls in perspective
    d.polygon(_s([(380, 90), (1540, 90), (1500, 560), (420, 560)]), fill=p["wall"])
    d.polygon(_s([(0, 0), (380, 90), (420, 560), (0, 1080)]), fill=_shade(p["wall"], 0.8))
    d.polygon(_s([(1920, 0), (1540, 90), (1500, 560), (1920, 1080)]), fill=_shade(p["wall"], 0.62))
    # build plate (textured PEI): speckle noise inside the plate polygon
    plate_poly = _s([(450, 560), (1470, 560), (1820, 1010), (100, 1010)])
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).polygon(plate_poly, fill=255)
    noise = _noise((w // 2, h // 2), 38, seed=1).resize((w, h), Image.NEAREST)
    tex = Image.merge("RGB", [noise.point(lambda v, c=c: max(0, min(255, round(c + (v - 128) * 0.35))))
                              for c in p["plate"]])
    img.paste(tex, (0, 0), mask)
    d.polygon(_s([(100, 1010), (1820, 1010), (1830, 1036), (90, 1036)]), fill=_shade(p["plate"], 0.55))
    _part(d, p["part"])
    _toolhead(d, p)
    # lighting: ambient × LED falloff from the top-left, then bloom
    lightmap = Image.new("L", (w, h), round(255 * p["amb"]))
    lightmap = ImageChops.add(lightmap, _blob((w, h), 520 * SS, 120 * SS, 1300 * SS, 1000 * SS, 255 * p["led"] * 0.6))
    img = ImageChops.multiply(img, Image.merge("RGB", [lightmap] * 3))
    if p["bloom"]:
        bloom = _blob((w, h), 520 * SS, 60 * SS, 700 * SS, 360 * SS, 255 * p["bloom"])
        img = ImageChops.screen(img, Image.merge("RGB", [bloom] * 3))
    # nozzle glow, vignette, grain
    img = ImageChops.screen(img, Image.merge("RGB", [_blob((w, h), 1062 * SS, 600 * SS, 40 * SS, 26 * SS, v)
                                                     for v in (150, 70, 10)]))
    img = img.resize((CAM_W, CAM_H), Image.LANCZOS)
    vig = ImageChops.invert(Image.radial_gradient("L")).resize((CAM_W, CAM_H)).point(lambda v: 150 + v * 105 // 255)
    img = ImageChops.multiply(img, Image.merge("RGB", [vig] * 3))
    grain = _noise((CAM_W, CAM_H), 10, seed=2)
    return Image.blend(img, ImageChops.overlay(img, Image.merge("RGB", [grain] * 3)), 0.35)


def _part(d: ImageDraw.ImageDraw, col) -> None:
    """A stackable box printed to 38 % of its height: front face with layer lines, rim, dark interior."""
    base_y, full_h = 860, 300
    top = base_y - full_h * PART_FILL  # ~746
    fl, fr, bl, br, rise = 740, 1180, 770, 1150, 150  # front/back x, back edge is `rise` higher
    d.polygon(_s([(fl, base_y), (fr, base_y), (fr, top), (fl, top)]), fill=_shade(col, 0.78))
    for i, y in enumerate(range(int(top) + 3, base_y, 4)):  # layer lines
        d.line(_s([(fl, y), (fr, y)]), fill=_shade(col, 0.70 if i % 2 else 0.84), width=SS)
    d.polygon(_s([(fr, base_y), (br, base_y - rise), (br, top - rise), (fr, top)]), fill=_shade(col, 0.6))
    outer = [(fl, top), (fr, top), (br, top - rise), (bl, top - rise)]
    t = 14
    inner = [(fl + t, top - 8), (fr - t, top - 8), (br - t + 2, top - rise + 8), (bl + t - 2, top - rise + 8)]
    d.polygon(_s(outer), fill=_shade(col, 1.05))
    d.polygon(_s(inner), fill=_shade(col, 0.32))
    # inner back wall face catches light; floor is darker
    d.polygon(_s([inner[3], inner[2], (br - t + 2, top - rise + 8 + full_h * PART_FILL * 0.6),
                  (bl + t - 2, top - rise + 8 + full_h * PART_FILL * 0.6)]), fill=_shade(col, 0.55))


def _toolhead(d: ImageDraw.ImageDraw, p) -> None:
    body, dark = _shade(p["wall"], 1.25 if p["amb"] < 0.9 else 0.55), (22, 23, 26)
    for y in (300, 336):  # X gantry rods
        d.rectangle(_s([(300, y), (1620, y + 18)]), fill=dark)
        d.line(_s([(300, y + 4), (1620, y + 4)]), fill=(70, 72, 78), width=2 * SS)
    d.rounded_rectangle(_s([(940, 230), (1190, 520)]), radius=26 * SS, fill=body)
    d.rounded_rectangle(_s([(960, 250), (1170, 500)]), radius=20 * SS, fill=_shade(body, 0.8))
    d.ellipse(_s([(1005, 300), (1125, 420)]), fill=dark)  # part-cooling fan
    for a in range(0, 360, 45):
        x, y = 1065 + 52 * math.cos(math.radians(a)), 360 + 52 * math.sin(math.radians(a))
        d.line(_s([(1065, 360), (x, y)]), fill=_shade(body, 0.7), width=4 * SS)
    d.ellipse(_s([(1048, 343), (1082, 377)]), fill=_shade(body, 0.9))
    d.rectangle(_s([(1030, 520), (1100, 560)]), fill=(60, 60, 64))  # heater block
    d.polygon(_s([(1048, 560), (1078, 560), (1066, 596), (1060, 596)]), fill=(201, 162, 74))  # brass nozzle


def crop_to(img: Image.Image, cx: float, cy: float, w: float, h: float, out: tuple[int, int]) -> Image.Image:
    box = (round(cx - w / 2), round(cy - h / 2), round(cx + w / 2), round(cy + h / 2))
    return img.crop(box).resize(out, Image.LANCZOS)


def main(argv: list[str]) -> int:
    out = Path(argv[0]) if argv else ROOT / "tests" / "fixtures"
    out.mkdir(parents=True, exist_ok=True)
    for light in LIGHTS:
        path = out / f"chamber-{light}.png"
        chamber(light).resize(OUT_SIZE, Image.LANCZOS).save(path, optimize=True)
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
