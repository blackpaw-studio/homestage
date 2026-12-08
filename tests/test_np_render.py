"""The Now Playing card's frames: pinned baselines, absolute anchors, and the static-layer cache.

Regenerate the baselines only with `uv run --frozen python scripts/card-baselines.py --write --only np-`
(orchestrator sign-off needed; see the script).
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta
from functools import cache
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from director.card.np_layout import FRAME, NpMedia, layout_now_playing
from director.card.np_render import NowPlayingRenderer, metrics, paint, tint
from tests.card_scenes import baseline_path
from tests.np_scenes import ASSETS, DEVICE, NOW, NP_SCENES, SIZE, TV, TZ, render_np_scene

GOLD = (255, 181, 71)


@cache
def rendered(name: str, size: int = SIZE):
    """Each scene rendered once per run: frames are only read."""
    return render_np_scene(NP_SCENES[name], size)


@pytest.mark.parametrize("name", sorted(NP_SCENES))
def test_frames_match_their_pinned_baselines(name: str) -> None:
    frame = rendered(name).image
    expected = Image.open(baseline_path(name)).convert("RGB")
    assert frame.size == (SIZE, SIZE) and frame.mode == "RGB"
    diff = ImageChops.difference(frame, expected).getbbox()
    assert diff is None, f"{name} differs from its baseline in {diff}"


@pytest.mark.parametrize("art", ["tv", "music", "movie", "long"])
def test_the_tint_is_the_designs(art: str) -> None:
    meta = json.loads((ASSETS / "art.json").read_text())[art]
    assert tint(Image.open(ASSETS / f"art-{art}.png")) == meta["tint"]


def luma(frame: Image.Image, x: int, y: int) -> int:
    r, g, b = frame.getpixel((x, y))
    return (r * 299 + g * 587 + b * 114) // 1000


@pytest.mark.parametrize("size", [SIZE, 720])
def test_the_bar_sits_at_its_y_and_fills_to_the_position(size: int) -> None:
    frame = rendered("np-tv", size).image
    k = size / FRAME

    def px(v: float) -> int:
        return round(v * k)

    track_x = px(1000)  # past the fill
    inside = [luma(frame, track_x, px(y)) for y in (958, 962, 966)]
    outside = [luma(frame, track_x, px(y)) for y in (950, 974)]
    assert min(inside) > max(outside) + 20  # the track, 956 to 968
    fill_end = 64 + 960 * TV.position / TV.duration
    r, g, b = frame.getpixel((px(fill_end - 6), px(962)))
    assert abs(r - GOLD[0]) < 8 and abs(g - GOLD[1]) < 8 and abs(b - GOLD[2]) < 8
    assert frame.getpixel((px(fill_end + 6), px(962)))[2] > 60  # grey track, not gold


def test_contained_artwork_sits_in_its_box_on_the_wash() -> None:
    scene = NP_SCENES["np-music"]
    result = rendered("np-music")
    art = scene.artwork()
    box = next(op for op in layout_now_playing(result.content, *metrics(2.0)).static if type(op).__name__ == "Art")
    assert (box.w, box.h) == (445, 445) and box.x == round((FRAME - 445) / 2) and box.y == 136
    inner = result.image.crop((box.x + 40, box.y + 40, box.x + box.w - 40, box.y + box.h - 40))
    source = art.resize((box.w, box.h), Image.LANCZOS).crop((40, 40, box.w - 40, box.h - 40))
    assert max(hi for _, hi in ImageChops.difference(inner, source).getextrema()) < 24


def reference(result, artwork: Image.Image | None, size: int = SIZE) -> Image.Image:
    """The whole frame painted in one pass (v2 paint.py), with no cache."""
    return paint(layout_now_playing(result.content, *metrics(2 * size / FRAME)), artwork, size)


@pytest.mark.parametrize("name", ["np-tv", "np-paused", "np-live", "np-noart"])
def test_cached_frames_equal_a_full_repaint(name: str) -> None:
    scene = NP_SCENES[name]
    renderer = NowPlayingRenderer(SIZE, TZ)
    artwork = scene.artwork()
    for dt in (0, 1):  # the first paints the static layer; the second reuses it
        result = renderer.render(scene.state, NOW + timedelta(seconds=dt), artwork=artwork, device=DEVICE)
        assert ImageChops.difference(result.image, reference(result, artwork)).getbbox() is None, dt


def test_the_cache_follows_the_item_and_the_minute() -> None:
    renderer = NowPlayingRenderer(SIZE, TZ)
    artwork = NP_SCENES["np-tv"].artwork()
    first = renderer.render(TV, NOW, artwork=artwork, device=DEVICE)
    later = renderer.render(TV, NOW + timedelta(minutes=1), artwork=artwork, device=DEVICE)
    assert first.content.now == "9:14" and later.content.now == "9:15"
    assert ImageChops.difference(later.image, reference(later, artwork)).getbbox() is None
    other = renderer.render(replace(TV, title="Hello, Ms. Cobel"), NOW, artwork=artwork, device=DEVICE)
    assert ImageChops.difference(other.image, reference(other, artwork)).getbbox() is None
    bare = renderer.render(TV, NOW, artwork=None, device=DEVICE)
    assert ImageChops.difference(bare.image, reference(bare, None)).getbbox() is None


def test_playing_frames_animate_and_still_ones_do_not() -> None:
    assert rendered("np-tv").animating
    assert not any(rendered(name).animating for name in ("np-paused", "np-live", "np-idle"))


def test_a_down_device_renders_its_idle_line() -> None:
    renderer = NowPlayingRenderer(SIZE, TZ)
    result = renderer.render(replace(TV, status="connecting", play_state="unknown"), NOW, artwork=None,
                             device=DEVICE)
    assert not isinstance(result.content, NpMedia) and result.content.line == "Waiting for Living Room"


MOCKUPS = ASSETS / "shots"
# The shared op painter supersamples rounded-rect masks 4x where the design's paint.py draws them
# straight at 2x, so a few antialiased pixels on the bar's and pause glyph's ends differ slightly.
MOCKUP_MEAN_DIFF = 0.1  # mean channel difference over the frame, out of 255
MOCKUP_EDGE_PIXELS = 64  # pixels that may differ by more than 15


@pytest.mark.parametrize("state", ["tv", "music", "paused", "noart", "long"])
def test_frames_match_the_v2_mockups_up_to_edge_antialiasing(state: str) -> None:
    diff = ImageChops.difference(rendered(f"np-{state}").image,
                                 Image.open(MOCKUPS / f"{state}-1088.png").convert("RGB")).convert("L")
    assert sum(diff.histogram()[16:]) <= MOCKUP_EDGE_PIXELS
    assert sum(i * n for i, n in enumerate(diff.histogram())) / (SIZE * SIZE) < MOCKUP_MEAN_DIFF


V3_SHOTS = Path(__file__).resolve().parents[1] / "docs/design/np-v3/shots"  # mock.py's renders, normative
V3_STATES = {"a-tv-poster": "np-poster", "b-tv-noart": "np-tv-noart", "c-title-only": "np-title-only",
             "c2-title-only-no-icon": "np-no-icon", "d-movie-still": "np-movie", "e-music": "np-music"}
V3_MEAN_DIFF = 0.1  # mean channel difference over the frame, out of 255
V3_EDGE_PIXELS = 64  # pixels that may differ by more than 15


def _mock_inputs(scene):
    """The scene's art and icon as mock.py feeds them: straight from the PNG, not through the decoder."""
    art = None if scene.art is None else Image.open(ASSETS / f"art-{scene.art}.png").convert("RGB")
    icon = None if scene.icon is None else Image.open(ASSETS / f"icon-{scene.icon}.png").convert("RGB")
    return art, icon


@pytest.mark.xfail(strict=True, reason="v3 card lands in steps 7-11")
@pytest.mark.parametrize("shot", sorted(V3_STATES))
def test_frames_match_the_v3_mockups(shot: str) -> None:
    scene = NP_SCENES[V3_STATES[shot]]
    art, icon = _mock_inputs(scene)
    renderer = NowPlayingRenderer(SIZE, TZ, icons=lambda _bundle: icon)
    frame = renderer.render(scene.state, NOW, artwork=art, device=DEVICE).image
    diff = ImageChops.difference(frame, Image.open(V3_SHOTS / f"{shot}.png").convert("RGB")).convert("L")
    assert sum(diff.histogram()[16:]) <= V3_EDGE_PIXELS
    assert sum(i * n for i, n in enumerate(diff.histogram())) / (SIZE * SIZE) < V3_MEAN_DIFF


@pytest.mark.xfail(strict=True, reason="the v3 clock lands in step 7")
def test_the_delivery_card_matches_the_v3_mockup() -> None:
    from tests.card_scenes import SCENES, render_scene

    frame = render_scene(SCENES["delivery-near"], SIZE).image
    assert ImageChops.difference(frame, Image.open(V3_SHOTS / "delivery-near.png").convert("RGB")).getbbox() is None
