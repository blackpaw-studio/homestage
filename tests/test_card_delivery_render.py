"""The delivery renderer: scrims, map, markers and overlay."""

import pytest

from director.card.delivery_render import scrim_mask

FRAME = 1088


def column(mask, x=0):
    return [mask.getpixel((x, y)) for y in range(mask.height)]


def test_the_scrim_ramps_match_the_mockup():
    col = column(scrim_mask(FRAME, door=False))
    assert col[0] == round(0.88 * 255)
    assert col[120] == round(0.44 * 255)
    assert col[240] == 0 and col[300] == 0 and col[440] == 0
    assert col[540] == round(0.48 * 255)
    assert col[640] == round(0.96 * 255) and col[1087] == round(0.96 * 255)
    assert all(b <= a for a, b in zip(col[:241], col[1:241]))
    assert all(b >= a for a, b in zip(col[440:], col[441:]))


def test_the_door_scrim_rises_higher():
    col = column(scrim_mask(FRAME, door=True))
    assert col[0] == round(0.88 * 255) and col[240] == 0
    assert col[280] == 0 and col[370] == round(0.48 * 255) and col[460] == round(0.96 * 255)


def test_the_scrim_is_uniform_across_each_row_and_scales_with_the_frame():
    mask = scrim_mask(FRAME, door=False)
    assert mask.getpixel((0, 540)) == mask.getpixel((FRAME - 1, 540))
    half = column(scrim_mask(FRAME // 2, door=False))
    assert half[320] == round(0.96 * 255) and half[120] == 0


def test_the_scrim_is_cached():
    assert scrim_mask(FRAME, door=False) is scrim_mask(FRAME, door=False)


# ---- the renderer -----------------------------------------------------------------

from director.card.camera import project, target_camera, tiles_for_camera, tile_level  # noqa: E402
from director.card.delivery_layout import DeliveryContent  # noqa: E402
from director.card.layout import BG  # noqa: E402
from tests.card_scenes import D_COURIER, D_HOME, D_STORE, SCENES, render_scene  # noqa: E402

GOLD = (255, 181, 71)
WHITE = (243, 243, 243)


BG_RGB = (11, 11, 13)
SCRIM_TOL = 2  # Image.composite rounds each channel once


def under_scrim(color, y, door=False):
    """`color` as it shows at row y under the scrim (the markers are painted before it, as in the mockup)."""
    m = scrim_mask(FRAME, door).getpixel((0, y)) / 255
    return tuple(c * (1 - m) + b * m for c, b in zip(color, BG_RGB))


def centroid(frame, color, cx, cy, r, door=False):
    xs, ys = [], []
    for y in range(int(cy) - r, int(cy) + r):
        want = under_scrim(color, min(max(y, 0), FRAME - 1), door)
        for x in range(int(cx) - r, int(cx) + r):
            if 0 <= x < frame.width and 0 <= y < frame.height and all(
                    abs(a - b) <= SCRIM_TOL for a, b in zip(frame.getpixel((x, y)), want)):
                xs.append(x + 0.5)
                ys.append(y + 0.5)
    assert xs, f"no {color} near {(cx, cy)}"
    return sum(xs) / len(xs), sum(ys) / len(ys)


@pytest.mark.parametrize("name,phase", [("delivery-preparing", "preparing"), ("delivery-prep", "picking_up"), ("delivery-otw", "on_the_way"),
                                        ("delivery-near", "nearby"), ("delivery-door", "at_door")])
def test_each_scene_renders_its_phase(name, phase):
    result = render_scene(SCENES[name])
    assert isinstance(result.content, DeliveryContent) and result.content.phase == phase
    assert result.image.size == (FRAME, FRAME) and result.image.mode == "RGB"


@pytest.mark.parametrize("key", ["otw", "near", "door"])
def test_the_courier_marker_sits_on_its_own_coordinates(key):
    """Absolute: the painted gold core against the courier's lat/lon through the frame's camera."""
    result = render_scene(SCENES[f"delivery-{key}"])
    cam = result.motion.camera
    phase = {"otw": "on_the_way", "near": "nearby", "door": "at_door"}[key]
    assert cam == target_camera(phase, [D_HOME, D_COURIER[key]])
    cx, cy = project(cam, D_COURIER[key])
    gx, gy = centroid(result.image, GOLD, cx, cy, 12, door=key == "door")
    assert abs(gx - cx) <= 1 and abs(gy - cy) <= 1


@pytest.mark.parametrize("scene", ["delivery-preparing", "delivery-prep"])
def test_home_and_the_restaurant_sit_on_their_coordinates_before_the_courier_leaves(scene):
    result = render_scene(SCENES[scene])
    cam = result.motion.camera
    for point in (D_HOME, D_STORE):
        x, y = project(cam, point)
        wx, wy = centroid(result.image, WHITE, x, y, 26)
        assert abs(wx - x) <= 1 and abs(wy - y) <= 1


def test_the_restaurant_marker_shows_only_in_preparing():
    result = render_scene(SCENES["delivery-otw"])
    x, y = project(result.motion.camera, D_STORE)
    if 0 <= x < FRAME and 0 <= y < FRAME:
        assert result.image.getpixel((int(x), int(y))) != WHITE


def test_without_a_usable_map_the_type_sits_on_bg_with_no_scrim():
    result = render_scene(SCENES["delivery-no-map"])
    bg = tuple(int(BG[i:i + 2], 16) for i in (1, 3, 5))
    assert all(result.image.getpixel((x, 4)) == bg for x in range(0, FRAME, 17))
    assert result.content.attribution is None and result.missing_tiles == ()
    assert result.motion.camera is None


def test_missing_tiles_cover_the_view_and_a_settled_frame_is_not_animating():
    scene = SCENES["delivery-otw"]
    result = render_scene(scene.__class__(**{**scene.__dict__, "tiles": False}))
    cam = result.motion.camera
    view = {(t.z, t.x, t.y) for t in tiles_for_camera(cam, tile_level(cam.zoom, None))}
    assert view <= set(result.missing_tiles)
    assert result.animating is False


def test_info_cards_return_no_motion():
    result = render_scene(SCENES["app-map"])
    assert result.motion is None and result.animating is False


def test_waiting_keeps_the_existing_waiting_layout():
    result = render_scene(SCENES["delivery-waiting"])
    assert result.content.waiting and result.motion is None


def test_a_phase_change_during_a_crossfade_waits_for_it_to_finish():
    """No cut from a half-blended frame: the running fade ends, then the next one starts."""
    from dataclasses import replace
    from datetime import timedelta

    from director.card.delivery_render import CROSSFADE_S, Fade
    from director.card.render import CardRenderer
    from tests.card_scenes import fake_tile_2x

    near, door = SCENES["delivery-near"], SCENES["delivery-door"]
    renderer = CardRenderer(FRAME, near.now.tzinfo)
    kw = dict(image=None, tile=fake_tile_2x, map_tiles=near.map_tiles, api_key=None)
    settled = renderer.render(near.card, near.ha, near.now, **kw).motion
    mid = replace(settled, fade=Fade("on_the_way", near.now - timedelta(seconds=CROSSFADE_S / 2)))
    during = renderer.render(door.card, door.ha, near.now, motion=mid, **kw)
    assert during.content.phase == "nearby" and during.motion.fade.old == "on_the_way"
    assert during.animating
    later = near.now + timedelta(seconds=CROSSFADE_S)
    ended = renderer.render(door.card, door.ha, later, motion=during.motion, **kw)
    assert ended.content.phase == "at_door" and ended.motion.fade.old == "nearby"
