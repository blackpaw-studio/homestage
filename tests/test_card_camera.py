"""The delivery map camera: continuous fit, clamp and easing, checked against the mockup."""

import json
import math
from pathlib import Path

import pytest

from director.card.camera import (
    EASE_TAU_S,
    GAP_S,
    MAX_DZ,
    Z_MAX,
    Z_MIN,
    Camera,
    ease,
    project,
    target_camera,
)

MAPS = json.loads((Path(__file__).parent / "fixtures/cards/maps-c.json").read_text())
# The mockup's synthetic positions, not anyone's home.
HOME = (41.0, -122.4)
STORE = (41.050866, -122.3742)
COURIER = {"otw": (41.029863, -122.3804), "near": (41.007864, -122.395), "door": (41.001195, -122.4006)}
PHASE = {"prep": "preparing", "otw": "on_the_way", "near": "nearby", "door": "at_door"}
FRAME_S = 0.5


def job_points(key: str) -> dict[str, tuple[float, float]]:
    return {"home": HOME, **({"store": STORE} if key == "prep" else {"courier": COURIER[key]})}


@pytest.mark.parametrize("key", ["prep", "otw", "near", "door"])
def test_the_fit_matches_the_mockup_zoom_and_every_marker_pixel(key):
    pts = job_points(key)
    cam = target_camera(PHASE[key], list(pts.values()))
    want = MAPS[f"c-{key}"]
    assert cam.zoom == pytest.approx(want["zoom"], abs=0.01)
    for name, (x, y) in want["markers"].items():
        px, py = project(cam, pts[name])
        assert abs(px - x) <= 1 and abs(py - y) <= 1, (name, (px, py), (x, y))


def test_the_zoom_clamps_between_city_and_street_level():
    assert target_camera("on_the_way", [HOME, (41.5, -121.4288)]).zoom == Z_MIN
    assert target_camera("at_door", [HOME, (HOME[0] + 1e-6, HOME[1])]).zoom == Z_MAX
    assert target_camera("at_door", [HOME, HOME]).zoom == Z_MAX


def test_a_lone_point_centres_in_the_fit_box():
    cam = target_camera("preparing", [HOME])
    x, y = project(cam, HOME)
    assert Z_MIN <= cam.zoom <= Z_MAX
    assert (x, y) == pytest.approx(((120 + 1088 - 120) / 2, (190 + 1088 - 636) / 2), abs=1e-6)


def run(start: Camera, target: Camera, steps: int) -> list[Camera]:
    cams, cam = [], start
    for _ in range(steps):
        cam = ease(cam, target, FRAME_S)
        cams.append(cam)
    return cams


FAR = target_camera("on_the_way", [HOME, COURIER["otw"]])
CLOSE = target_camera("at_door", [HOME, COURIER["door"]])


def test_easing_snaps_on_the_first_frame_and_after_a_gap():
    assert ease(None, FAR, FRAME_S) == FAR
    assert ease(CLOSE, FAR, GAP_S + 0.1) == FAR


def test_easing_is_monotone_never_overshoots_and_caps_zoom_per_frame():
    cams = run(FAR, CLOSE, 60)
    zooms = [FAR.zoom] + [c.zoom for c in cams]
    assert all(b >= a for a, b in zip(zooms, zooms[1:]))
    assert all(z <= CLOSE.zoom for z in zooms)
    assert all(b - a <= MAX_DZ + 1e-9 for a, b in zip(zooms, zooms[1:]))
    xs = [FAR.cx] + [c.cx for c in cams]
    lo, hi = sorted((FAR.cx, CLOSE.cx))
    assert all(lo - 1e-12 <= x <= hi + 1e-12 for x in xs)


def test_easing_converges_exactly_and_stays_put():
    cams = run(FAR, CLOSE, 60)
    settled = next(i for i, c in enumerate(cams) if c == CLOSE)
    assert settled * FRAME_S < 10 * EASE_TAU_S
    assert all(c == CLOSE for c in cams[settled:])


def test_a_small_gps_step_moves_the_camera_only_part_way():
    nudged = target_camera("on_the_way", [HOME, (COURIER["otw"][0] - 0.0005, COURIER["otw"][1])])
    step = ease(FAR, nudged, FRAME_S)
    assert FAR.zoom < step.zoom < nudged.zoom


def test_a_move_in_x_alone_eases_part_way_instead_of_snapping():
    start = Camera(14.0, 100.0, 100.0)
    target = Camera(14.0, 100.01, 100.0)  # 0.01 world units at z14 ≈ 164 px
    step = ease(start, target, FRAME_S)
    assert start.cx < step.cx < target.cx
    share = 1 - math.exp(-FRAME_S / EASE_TAU_S)
    assert step.cx - start.cx == pytest.approx(share * 0.01, rel=1e-6)


def test_a_quiet_spell_before_a_new_target_still_eases_one_frame_at_a_time():
    start = Camera(14.0, 100.0, 100.0)
    target = Camera(14.2, 100.004, 100.004)
    after_quiet = ease(start, target, 20.0)  # last render 20 s ago, under GAP_S
    one_frame = ease(start, target, FRAME_S)
    assert after_quiet == one_frame
