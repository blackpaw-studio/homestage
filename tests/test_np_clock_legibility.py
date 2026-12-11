"""The shared header's clock stays readable over bright or busy pictures, on every layout that has one under it."""

from __future__ import annotations

from collections.abc import Callable
import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from director.card.header.clock import clock_pose, clock_slot
from director.card.header.paint import HeaderPose, ink_mask, paint_header
from director.card.header.tokens import LABEL, RESERVE
from director.card.render import CardRenderer
from director.card.np_render import NowPlayingRenderer
from tests.card_scenes import NOW as CARD_NOW
from tests.card_scenes import PANEL_SCENES, SCENES, panel_overlay, simulate_frost
from tests.card_scenes import SIZE as CARD_SIZE
from tests.card_scenes import TZ as CARD_TZ
from tests.np_scenes import DEVICE, NOW, SIZE, TV, TZ

MIN_CONTRAST = 3.0  # WCAG's floor for large text: glyph luminance vs its surroundings
RING_PX = 14  # how far around each glyph counts as "immediately around"
BRIGHT = (250, 250, 252)


def poster(kind: str, size=(800, 1200)) -> Image.Image:
    if kind == "bright":
        return Image.new("RGB", size, BRIGHT)
    art = Image.new("RGB", size, (30, 70, 160))
    draw = ImageDraw.Draw(art)
    for x in range(0, size[0], 80):  # big white lettering-like blocks right behind the clock
        draw.rectangle((x + 8, 60, x + 64, 330), fill=(245, 247, 250))
    return art


def lum(rgb) -> float:
    def lin(c: int) -> float:
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def mean_lum(image: Image.Image, mask: Image.Image) -> float:
    px, m = image.load(), mask.load()
    vals = [lum(px[x, y]) for y in range(image.height) for x in range(image.width) if m[x, y]]
    return sum(vals) / len(vals)


def bright_tile(z: int, x: int, y: int) -> Image.Image:
    return Image.new("RGB", (256, 256), BRIGHT)


def bright_video() -> Image.Image:
    return Image.new("RGB", (960, 540), BRIGHT)


def np_inner(kind: str) -> Image.Image:
    return NowPlayingRenderer(SIZE, TZ).render(TV, NOW, artwork=poster(kind), device=DEVICE).image


def card_inner(name: str, **kw) -> Image.Image:
    scene = SCENES[name]
    result = CardRenderer(CARD_SIZE, CARD_TZ).render(scene.card, scene.ha, scene.now or CARD_NOW, tile=bright_tile,
                                                     map_tiles=scene.map_tiles, api_key=None, **{"image": None, **kw})
    return result.image


# Each layout's own frame (no header yet) over a bright picture, and how to put the header on it.
def _plain(inner: Callable[[], Image.Image]):
    def build(pose: HeaderPose) -> tuple[Image.Image, Image.Image]:
        base = inner()
        return base, paint_header(base, pose)
    return build


def _panel(pose: HeaderPose) -> tuple[Image.Image, Image.Image]:
    overlay = panel_overlay(PANEL_SCENES["panel-bright"])
    video = bright_video()
    return simulate_frost(video, overlay), simulate_frost(video, paint_header(overlay, pose))


LAYOUTS = {
    "np-title-art": _plain(lambda: np_inner("title")),
    "np-bright-poster": _plain(lambda: np_inner("bright")),
    "info-map": _plain(lambda: card_inner("map-highlight-image")),
    "info-no-map": _plain(lambda: card_inner("nomap-many")),
    "delivery": _plain(lambda: card_inner("delivery-near")),
    "progress-camera": _plain(lambda: card_inner("progress-camera", image=bright_video().convert("RGB"))),
    "stream-panel": _panel,
}


@pytest.mark.parametrize("layout", LAYOUTS)
def test_the_header_clock_contrasts_with_what_is_right_around_its_glyphs(layout: str) -> None:
    pose = HeaderPose(clock_pose(clock_slot(NOW, TZ), docked=False))
    base, with_header = LAYOUTS[layout](pose)
    top = (0, 0, with_header.width, RESERVE)
    glyph = ink_mask(pose, (with_header.width, RESERVE)).point(lambda v: 255 if v > 128 else 0)
    assert glyph.getbbox() is not None
    ring = glyph.filter(ImageFilter.MaxFilter(2 * RING_PX + 1))
    ring = ImageChops.subtract(ring, glyph.filter(ImageFilter.MaxFilter(5)))
    label = tuple(int(LABEL[i:i + 2], 16) for i in (1, 3, 5))
    contrast = (lum(label) + 0.05) / (mean_lum(with_header.crop(top), ring) + 0.05)
    assert contrast >= MIN_CONTRAST, (layout, contrast)
    assert ImageChops.difference(with_header, base).getbbox() is not None  # and the clock is really on it
