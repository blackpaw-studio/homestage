"""Card frames against pinned PNG baselines, plus absolute marker anchors.

Regenerate the baselines only with `uv run --frozen python scripts/card-baselines.py --write`
(orchestrator sign-off needed; see the script).
"""

import pytest
from PIL import Image, ImageChops

from director.card.geo import fit
from director.card.layout import DESIGN, Picture, layout_card
from director.card.render import MAP_PAD, CardRenderer, measure
from director.map_tiles import MapTiles
from tests.card_scenes import (
    COURIER,
    HOME,
    NOW,
    SCENES,
    SIZE,
    TILES,
    TZ,
    baseline_path,
    fake_tile,
    photo,
    render_scene,
)

GOLD = (255, 181, 71)
WHITE = (243, 243, 243)


def render(name: str) -> Image.Image:
    return render_scene(SCENES[name], SIZE).image


@pytest.mark.parametrize("name", sorted(SCENES))
def test_frames_match_their_pinned_baselines(name):
    frame = render(name)
    expected = Image.open(baseline_path(name)).convert("RGB")
    assert frame.size == (SIZE, SIZE) and frame.mode == "RGB"
    diff = ImageChops.difference(frame, expected).getbbox()
    assert diff is None, f"{name} differs from its baseline in {diff}"


def _map_op(result) -> Picture:
    """The map's box as the layout placed it (its width depends on the highlight tile)."""
    return next(op for op in layout_card(result.content, measure) if isinstance(op, Picture) and op.kind == "map")


def _expected_px(point, view, area: Picture) -> tuple[float, float]:
    k = SIZE / DESIGN
    x, y = view.to_area(*point)
    return (area.x + x) * k, (area.y + y) * k


def _centroid(frame: Image.Image, color, box) -> tuple[float, float]:
    xs, ys = [], []
    x0, y0, x1, y1 = box
    for y in range(y0, y1):
        for x in range(x0, x1):
            if frame.getpixel((x, y)) == color:
                xs.append(x + 0.5)
                ys.append(y + 0.5)
    assert xs, f"no {color} pixels in {box}"
    return sum(xs) / len(xs), sum(ys) / len(ys)


def test_markers_sit_exactly_on_their_own_coordinates():
    """Absolute, not relative: each marker against its own lat/lon, never against each other."""
    result = render_scene(SCENES["map-highlight-image"], SIZE)
    frame, area = result.image, _map_op(result)
    view = fit([COURIER, HOME], area.w, area.h, MAP_PAD)
    cx, cy = _expected_px(COURIER, view, area)
    gx, gy = _centroid(frame, GOLD, (int(cx) - 20, int(cy) - 20, int(cx) + 20, int(cy) + 20))
    assert abs(gx - cx) <= 1 and abs(gy - cy) <= 1
    hx, hy = _expected_px(HOME, view, area)
    wx, wy = _centroid(frame, WHITE, (int(hx) - 30, int(hy) - 30, int(hx) + 30, int(hy) + 30))
    assert abs(wx - hx) <= 1 and abs(wy - hy) <= 1


def test_the_tracker_marker_follows_the_tracker_alone_when_home_is_unknown():
    scene = SCENES["map-highlight-image"]
    alone = render_scene(scene.__class__(scene.card, scene.ha.__class__(home=None, entities=scene.ha.entities)), SIZE)
    area = _map_op(alone)
    view = fit([COURIER], area.w, area.h, MAP_PAD)
    cx, cy = _expected_px(COURIER, view, area)
    gx, gy = _centroid(alone.image, GOLD, (int(cx) - 20, int(cy) - 20, int(cx) + 20, int(cy) + 20))
    assert abs(gx - cx) <= 1 and abs(gy - cy) <= 1


def test_missing_tiles_are_reported_so_the_feed_can_fetch_them():
    result = render_scene(SCENES["map-blank-tiles"], SIZE)
    assert result.missing_tiles and all(len(t) == 3 for t in result.missing_tiles)
    assert render_scene(SCENES["map-highlight-image"], SIZE).missing_tiles == ()


def test_a_keyed_template_without_a_key_renders_the_no_map_layout():
    scene = SCENES["map-highlight-image"]
    keyed = MapTiles(url_template="https://t.example/{z}/{x}/{y}.png?key={key}", attribution="a")
    renderer = CardRenderer(SIZE, TZ)
    result = renderer.render(scene.card, scene.ha, NOW, image=photo(), tile=lambda z, x, y: fake_tile(z, x, y),
                             map_tiles=keyed, api_key=None)
    assert result.content.variant == "no_map" and result.missing_tiles == ()


def test_the_frame_is_the_requested_size():
    scene = SCENES["waiting"]
    result = CardRenderer(720, TZ).render(scene.card, scene.ha, NOW, image=None, tile=lambda z, x, y: None,
                                          map_tiles=TILES, api_key=None)
    assert result.image.size == (720, 720)


def test_the_clock_reads_the_injected_now_in_the_directors_zone():
    from datetime import timedelta

    scene = SCENES["map-highlight-image"]
    renderer = CardRenderer(SIZE, TZ)

    def clock_at(now):
        return renderer.render(scene.card, scene.ha, now, image=None, tile=lambda z, x, y: None, map_tiles=TILES,
                               api_key=None).content.clock

    assert clock_at(NOW) == "7:30"
    assert clock_at(NOW + timedelta(seconds=59)) == "7:30"
    assert clock_at(NOW + timedelta(seconds=60)) == "7:31"


# ---- the progress layout --------------------------------------------------------------------------

def _progress_card(title="Laundry", **update):
    from director.rules import Card, CardField, ProgressRoles

    return Card(title=title, layout="progress",
                fields=(CardField(label="Done", entity_id="sensor.w_end"),
                        CardField(label="Started", entity_id="sensor.w_start"),
                        CardField(label="Cycle", entity_id="sensor.w_cycle")),
                progress=ProgressRoles(end=0, start=1, details=(2,))).model_copy(update=update)


def _progress_frame(card, entities=None, connected=True) -> Image.Image:
    from datetime import timedelta

    from tests.card_scenes import FakeHaView, ent

    live = {"sensor.w_end": ent((NOW + timedelta(minutes=18)).isoformat(), device_class="timestamp"),
            "sensor.w_start": ent((NOW - timedelta(minutes=32)).isoformat(), device_class="timestamp"),
            "sensor.w_cycle": ent("Rinse")}
    ha = FakeHaView(connected=connected, entities=live if entities is None else entities)
    return CardRenderer(SIZE, TZ).render(card, ha, NOW, image=None, tile=lambda z, x, y: None, map_tiles=TILES,
                                         api_key=None).image


def _info_twin(card):
    return card.model_copy(update={"layout": "info", "progress": None})


def test_a_progress_card_with_no_end_renders_exactly_like_the_info_layout():
    from tests.card_scenes import ent

    card = _progress_card()
    gone = {"sensor.w_end": ent("unavailable"), "sensor.w_cycle": ent("Rinse")}
    assert _progress_frame(card, gone).tobytes() == _progress_frame(_info_twin(card), gone).tobytes()


def test_a_progress_card_while_home_assistant_is_down_renders_exactly_like_the_info_layout():
    card = _progress_card()
    assert (_progress_frame(card, connected=False).tobytes()
            == _progress_frame(_info_twin(card), connected=False).tobytes())


def test_a_live_progress_card_is_not_the_info_layout():
    card = _progress_card()
    assert _progress_frame(card).tobytes() != _progress_frame(_info_twin(card)).tobytes()


def test_the_icon_colour_follows_the_title_and_is_stable():
    from director.card.progress_layout import ICON_SIDE, ICON_TOP

    def corner(title):
        frame = _progress_frame(_progress_card(title))
        k = SIZE / 1088
        return frame.getpixel((round((64 + 12) * k), round((ICON_TOP + ICON_SIDE / 2) * k)))

    assert corner("Laundry") == corner("Laundry")
    assert corner("Laundry") != corner("Dishwasher")


# ---- a camera or image behind the progress layout -------------------------------------------------

def _photo_card(entity: str | None, **update):
    return _progress_card(image_entity=entity, **update)


def _with_picture(card, picture, image_at=None) -> Image.Image:
    from datetime import timedelta

    from tests.card_scenes import FakeHaView, ent

    live = {"sensor.w_end": ent((NOW + timedelta(minutes=18)).isoformat(), device_class="timestamp"),
            "sensor.w_start": ent((NOW - timedelta(minutes=32)).isoformat(), device_class="timestamp"),
            "sensor.w_cycle": ent("Rinse")}
    return CardRenderer(SIZE, TZ).render(card, FakeHaView(connected=True, entities=live), NOW, image=picture,
                                         tile=lambda z, x, y: None, map_tiles=TILES, api_key=None,
                                         image_at=image_at).image


RED = (200, 30, 30)


def test_a_progress_card_with_a_picture_fills_the_frame_with_it():
    frame = _with_picture(_photo_card("image.cam"), Image.new("RGBA", (1920, 1080), RED))
    assert frame.getpixel((200, 270)) == RED  # between the two scrims, clear of every text


def test_the_scrims_darken_the_picture_behind_the_clock_and_the_progress_block():
    frame = _with_picture(_photo_card("image.cam"), Image.new("RGBA", (64, 64), (255, 255, 255)))
    middle, top, bottom = (frame.getpixel(p)[0] for p in ((60, 270), (60, 4), (60, 1084)))
    assert top < middle and bottom < middle and bottom < 80


def test_a_camera_card_shows_the_snapshot_chip_and_an_image_card_does_not():
    from datetime import timedelta

    picture, taken = Image.new("RGBA", (64, 64), RED), NOW - timedelta(seconds=3)
    camera = _with_picture(_photo_card("camera.printer"), picture, taken)
    image = _with_picture(_photo_card("image.cam"), picture, taken)
    plain = _with_picture(_photo_card("camera.printer"), picture, None)
    assert image.tobytes() == plain.tobytes()  # no chip without a camera, or without a fetch time
    assert camera.tobytes() != plain.tobytes()


def test_a_camera_card_whose_picture_was_dropped_renders_exactly_like_a_card_without_one():
    assert (_with_picture(_photo_card("camera.printer"), None).tobytes()
            == _with_picture(_photo_card(None), None).tobytes())


def test_the_card_without_a_picture_is_not_changed_by_having_an_image_entity():
    assert _with_picture(_photo_card("image.cam"), None).tobytes() == _with_picture(_photo_card(None), None).tobytes()
