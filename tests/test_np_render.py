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
from PIL import Image, ImageChops, ImageFilter

from director.card.np_layout import ART, FRAME, NpMedia, layout_now_playing
from director.card.np_render import NowPlayingRenderer, icon_image, metrics, paint, tint
from tests.card_scenes import baseline_path
from tests.np_scenes import ASSETS, DEVICE, NOW, NP_SCENES, SIZE, TV, TZ, render_np_scene

GOLD = (255, 181, 71)


@cache
def rendered(name: str, size: int = SIZE):
    """Each scene rendered once per run: frames are only read."""
    return render_np_scene(NP_SCENES[name], size)


# Regenerated once, at plan step 11, after the v3 card lands (steps 7-10 each change these frames).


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
    assert box.w == box.h and box.x + box.w / 2 == FRAME / 2 and box.y == ART.top  # square art: centred
    x, y, side = round(box.x), round(box.y), round(box.w)
    inner = result.image.crop((x + 40, y + 40, x + side - 40, y + side - 40))
    source = art.resize((side, side), Image.LANCZOS).crop((40, 40, side - 40, side - 40))
    # the box sits on a half pixel (x 333.5, as the mockup draws it): blur away the sub-pixel shift
    soft = ImageFilter.GaussianBlur(2)
    assert max(hi for _, hi in ImageChops.difference(inner.filter(soft), source.filter(soft)).getextrema()) < 24


def test_a_portrait_poster_shows_at_the_right_edge_and_fades_into_the_wash_on_its_left() -> None:
    poster = Image.open(ASSETS / "art-movie.png").convert("RGB")
    frame = NowPlayingRenderer(SIZE, TZ).render(TV, NOW, artwork=poster, device=DEVICE).image
    k = poster.height / 1000  # the poster is drawn 1000 px tall from the top, against the right edge
    w = poster.width / k
    for y in (300, 500):
        source = poster.getpixel((poster.width - 1 - round(20 * k), round(y * k)))
        drawn = frame.getpixel((FRAME - 20, y))
        assert max(abs(a - b) for a, b in zip(source, drawn)) < 24, (y, source, drawn)
    left = frame.getpixel((round(FRAME - w) + 4, 300))  # its left edge has faded out entirely
    wash = frame.getpixel((round(FRAME - w) - 40, 300))
    assert max(abs(a - b) for a, b in zip(left, wash)) < 6


def test_the_resolved_icon_is_drawn_and_a_missing_one_falls_back_to_the_monogram() -> None:
    red = Image.new("RGB", (512, 512), (220, 30, 30))
    icons: dict[str, Image.Image] = {}
    renderer = NowPlayingRenderer(SIZE, TZ, icons=icons.get)
    bare = replace(NP_SCENES["np-noart"].state, app_id="com.example.player", app_name="Example+")
    first = renderer.render(bare, NOW, artwork=None, device=DEVICE)
    icon = next(op for op in layout_now_playing(first.content, *metrics(2.0)).static if type(op).__name__ == "Icon")
    middle = (round(icon.x + icon.side / 2), round(icon.y + icon.side * 0.15))  # above the glyph
    assert first.image.getpixel(middle) != (220, 30, 30)  # the monogram
    assert ImageChops.difference(first.image, reference(first, None, icons=icons.get)).getbbox() is None
    icons["com.example.player"] = red  # the lookup finished: the next frame shows the icon
    second = renderer.render(bare, NOW, artwork=None, device=DEVICE)
    assert second.image.getpixel(middle) == (220, 30, 30)
    assert ImageChops.difference(second.image, reference(second, None, icons=icons.get)).getbbox() is None
    r, g, b = second.image.getpixel((150, 300))  # the glow behind the icon takes its hue
    assert r > g + 8 and r > b + 8


def test_an_app_without_a_name_gets_its_bundle_ids_monogram_not_the_fallback_names() -> None:
    from director.card.np_icon import monogram

    unnamed = replace(NP_SCENES["np-noart"].state, app_id="com.example.player", app_name=None)
    result = NowPlayingRenderer(SIZE, TZ).render(unnamed, NOW, artwork=None, device=DEVICE)
    expected = paint(layout_now_playing(result.content, *metrics(2.0)), None, SIZE, icon=monogram(None, "com.example.player"))
    assert ImageChops.difference(result.image, expected).getbbox() is None  # "P", not "A" from "Apple TV"


def reference(result, artwork: Image.Image | None, size: int = SIZE, icons=None) -> Image.Image:
    """The whole frame painted in one pass, with no cache."""
    content = result.content
    icon = icon_image(icons, content.app_id, content.app) if isinstance(content, NpMedia) else None
    return paint(layout_now_playing(result.content, *metrics(2 * size / FRAME)), artwork, size, icon=icon)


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


V3_SHOTS = Path(__file__).resolve().parents[1] / "docs/design/np-v3/shots"  # mock.py's renders, normative
V3_STATES = {"a-tv-poster": "np-poster", "b-tv-noart": "np-tv-noart", "c-title-only": "np-title-only",
             "c2-title-only-no-icon": "np-no-icon", "d-movie-still": "np-movie", "e-music": "np-music"}


def _mock_inputs(scene):
    """The scene's art and icon as mock.py feeds them: straight from the PNG, not through the decoder."""
    art = None if scene.art is None else Image.open(ASSETS / f"art-{scene.art}.png").convert("RGB")
    icon = None if scene.icon is None else Image.open(ASSETS / f"icon-{scene.icon}.png").convert("RGB")
    return art, icon


@pytest.mark.parametrize("shot", sorted(V3_STATES))
def test_frames_match_the_v3_mockups(shot: str) -> None:
    """Fed the mockup's own inputs, the card paints its shot exactly (pinned like the baselines)."""
    scene = NP_SCENES[V3_STATES[shot]]
    art, icon = _mock_inputs(scene)
    renderer = NowPlayingRenderer(SIZE, TZ, icons=lambda _bundle: icon)
    frame = renderer.render(scene.state, NOW, artwork=art, device=DEVICE).image
    assert ImageChops.difference(frame, Image.open(V3_SHOTS / f"{shot}.png").convert("RGB")).getbbox() is None


def test_the_delivery_card_matches_the_v3_mockup() -> None:
    from tests.card_scenes import SCENES, render_scene

    frame = render_scene(SCENES["delivery-near"], SIZE).image
    assert ImageChops.difference(frame, Image.open(V3_SHOTS / "delivery-near.png").convert("RGB")).getbbox() is None
