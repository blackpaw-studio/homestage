"""Card frames against pinned PNG baselines, plus absolute marker anchors.

Regenerate the baselines only with `uv run --frozen python scripts/card-baselines.py --write`
(orchestrator sign-off needed; see the script).
"""

import math
from datetime import datetime, timezone

import pytest
from PIL import Image, ImageChops

from director.card.event.model import EventSpec
from director.card.geo import fit
from director.card.layout import DESIGN, Picture, layout_card
from director.card.render import HOME_INNER, MAP_PAD, CardRenderer, RenderResult, measure
from director.map_tiles import MapTiles
from director.rules import Card
from tests.card_scenes import (
    COURIER,
    HEADER_PAIR_SCENES,
    HOME,
    NOW,
    PANEL_SCENES,
    SCENES,
    SIZE,
    TILES,
    TZ,
    baseline_path,
    fake_tile,
    photo,
    render_header_pair_scene,
    render_panel_scene,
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


@pytest.mark.parametrize("name", sorted(HEADER_PAIR_SCENES))
def test_header_pairs_match_their_pinned_baselines(name):
    frame = render_header_pair_scene(HEADER_PAIR_SCENES[name]).image
    expected = Image.open(baseline_path(name)).convert("RGB")
    assert frame.size == expected.size and frame.mode == "RGB"
    diff = ImageChops.difference(frame, expected).getbbox()
    assert diff is None, f"{name} differs from its baseline in {diff}"


@pytest.mark.parametrize("name", sorted(PANEL_SCENES))
def test_panel_frames_match_their_pinned_baselines(name):
    frame = render_panel_scene(PANEL_SCENES[name]).image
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


def _centroid(frame: Image.Image, color, box, within: float | None = None, tint: int = 0) -> tuple[float, float]:
    """The centroid of the `color` pixels in `box`; `within` keeps only those this close to the box's centre
    (a neighbouring marker's ring of the same colour can reach into the box), and `tint` accepts pixels off the
    colour by up to that much per channel (a neighbouring marker's glow tints what it covers)."""
    xs, ys = [], []
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    for y in range(y0, y1):
        for x in range(x0, x1):
            if within is not None and math.hypot(x + 0.5 - cx, y + 0.5 - cy) > within:
                continue
            if all(abs(a - b) <= tint for a, b in zip(frame.getpixel((x, y)), color)):
                xs.append(x + 0.5)
                ys.append(y + 0.5)
    assert xs, f"no {color} pixels in {box}"
    return sum(xs) / len(xs), sum(ys) / len(ys)


HALO_TINT = 60  # per channel: the courier's halo (22 % gold) over the white disc, as the map is now shorter


def test_markers_sit_exactly_on_their_own_coordinates():
    """Absolute, not relative: each marker against its own lat/lon, never against each other."""
    result = render_scene(SCENES["map-highlight-image"], SIZE)
    frame, area = result.image, _map_op(result)
    view = fit([COURIER, HOME], area.w, area.h, MAP_PAD)
    cx, cy = _expected_px(COURIER, view, area)
    gx, gy = _centroid(frame, GOLD, (int(cx) - 20, int(cy) - 20, int(cx) + 20, int(cy) + 20))
    assert abs(gx - cx) <= 1 and abs(gy - cy) <= 1
    hx, hy = _expected_px(HOME, view, area)
    disc = HOME_INNER / 2 * SIZE / DESIGN  # the home marker's white disc; the courier's ring is a marker away
    wx, wy = _centroid(frame, WHITE, (round(hx) - 30, round(hy) - 30, round(hx) + 30, round(hy) + 30), within=disc + 1,
                      tint=HALO_TINT)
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


def test_a_progress_card_without_a_picture_has_no_icon_tile_and_a_neutral_glow():
    from director.card.progress_layout import HEADER_TOP

    def spread(title):
        frame = _progress_frame(_progress_card(title))
        k = SIZE / 1088
        # the header row's top band: where the icon tile was, above the title's cap height
        pixels = [frame.getpixel((round(x * k), round((HEADER_TOP + 8) * k))) for x in range(64, 200, 8)]
        return max(max(p) - min(p) for p in pixels)

    assert spread("Laundry") <= 4 and spread("Dishwasher") <= 4  # grey for every title: no tinted tile, no tinted glow
    assert _progress_frame(_progress_card("Laundry")).tobytes() == _progress_frame(_progress_card("Laundry")).tobytes()
    same_colours = {_progress_frame(_progress_card(t)).getpixel((20, 20)) for t in ("Laundry", "Dishwasher", "Oven")}
    assert len(same_colours) == 1  # the title no longer picks a colour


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


# ---- the photo scrim keeps the grey text readable ---------------------------------------------------

def _linear(v: int) -> float:
    c = v / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _luminance(rgb) -> float:
    r, g, b = (_linear(v) for v in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _worst_text2_contrast(picture, crop=None) -> float:
    """TEXT2 against the brightest backdrop pixel behind each of its runs on the progress layout."""
    from director.card.layout import TEXT2, Text
    from director.card.progress_layout import layout_progress
    from director.card.progress_render import photo_backdrop
    from director.card.progress_state import progress_content
    from tests.card_scenes import PRINT_ENTITIES, PRINT_FIELDS, FakeHaView
    from director.rules import Card, ProgressRoles

    card = Card(title="Printer", fields=PRINT_FIELDS, layout="progress", image_entity="camera.printer",
                progress=ProgressRoles(end=0, start=1, details=(2, 3)))
    content = progress_content(card, FakeHaView(entities=PRINT_ENTITIES), NOW, TZ)
    back = photo_backdrop(picture, SIZE, crop)
    lum_text2 = _luminance(tuple(int(TEXT2[i:i + 2], 16) for i in (1, 3, 5)))
    worst, runs = float("inf"), 0
    for op in layout_progress(content, measure):
        if not (isinstance(op, Text) and op.color == TEXT2):
            continue
        runs += 1
        width = measure(op.s, op.size, op.weight)
        x0 = round(op.x - width) if op.align == "right" else round(op.x)
        box = (max(0, x0), round(op.base - op.size * 0.73), min(SIZE, x0 + round(width)), round(op.base + op.size * 0.22))
        raw = back.crop(box).tobytes()
        brightest = max(_luminance(px) for px in zip(raw[0::3], raw[1::3], raw[2::3]))
        worst = min(worst, (lum_text2 + 0.05) / (brightest + 0.05))
    assert runs == 3  # the title, the rest of the details and the time left
    return worst


def _fixture(name: str) -> Image.Image:
    from tests.card_scenes import FIXTURES

    return Image.open(FIXTURES.parent / name).convert("RGBA")


@pytest.mark.parametrize("picture", ["chamber-normal.png", "chamber-bright.png", "white"])
@pytest.mark.parametrize("crop", [None, "bottom"])
def test_the_grey_text_keeps_4_5_to_1_over_the_brightest_pixel_behind_it(picture, crop):
    from director.rules import CropPatch

    image = Image.new("RGBA", (960, 540), (255, 255, 255, 255)) if picture == "white" else _fixture(picture)
    box = CropPatch(x=280, y=140, size=400) if crop else None
    assert _worst_text2_contrast(image, box) >= 4.5


# ---- an image crop replaces the centred cover crop --------------------------------------------------

def _halves() -> Image.Image:
    """200x100: red on the left half, blue on the right, so the centred square is half of each."""
    img = Image.new("RGBA", (200, 100), (0, 0, 220, 255))
    img.paste(Image.new("RGBA", (100, 100), RED + (255,)), (0, 0))
    return img


@pytest.mark.parametrize("entity", ["image.cam", "camera.printer"])
def test_an_image_crop_picks_which_square_of_the_picture_fills_the_card(entity):
    from director.rules import CropPatch

    centred = _with_picture(_photo_card(entity), _halves())
    cropped = _with_picture(_photo_card(entity, image_crop=CropPatch(x=0, y=0, size=100)), _halves())
    assert centred.getpixel((800, 270))[2] > 200  # the centred square's right half is blue
    assert cropped.getpixel((800, 270)) == RED  # the crop is all red


def test_an_image_crop_that_does_not_fit_the_picture_falls_back_to_the_centred_crop():
    from director.rules import CropPatch

    too_big = _photo_card("camera.printer", image_crop=CropPatch(x=0, y=0, size=400))
    assert _with_picture(too_big, _halves()).tobytes() == _with_picture(_photo_card("camera.printer"), _halves()).tobytes()


def test_an_image_crop_does_nothing_while_there_is_no_picture():
    from director.rules import CropPatch

    cropped = _photo_card("camera.printer", image_crop=CropPatch(x=0, y=0, size=100))
    assert _with_picture(cropped, None).tobytes() == _with_picture(_photo_card(None), None).tobytes()


# ---- the agenda layout -----------------------------------------------------------------------------


def test_an_agenda_card_renders_without_a_home_assistant_connection():
    from dataclasses import replace

    from tests.card_scenes import ent, render_scene

    scene = SCENES["agenda-day"]
    down = replace(scene, ha=replace(scene.ha, connected=False))
    assert render_scene(down).content.hero is None  # the in-process day is not what HA's link is about
    live = render_scene(scene).content
    assert live.hero.title == "Standup"


def test_an_agenda_card_with_no_day_yet_is_the_date_alone():
    from dataclasses import replace

    from tests.card_scenes import FakeHaView, render_scene

    blank = replace(SCENES["agenda-day"], ha=FakeHaView(entities={}))
    content = render_scene(blank).content
    assert content.date == "Monday, December 21" and content.hero is None and content.rows == ()


# ---- event cards ----------------------------------------------------------------------------------


def test_an_event_card_is_drawn_as_its_still_without_home_assistant(monkeypatch):
    from tests.card_scenes import FakeHaView

    drawn = []
    still = RenderResult(Image.new("RGB", (96, 96), "red"), None, ())
    monkeypatch.setattr("director.card.event.still.render_still",
                        lambda spec, song, size: drawn.append((spec, song, size)) or still)
    card = Card(title="Robin's birthday", layout="event",
                event={"type": "birthday", "name": "Robin", "age": 7, "player": {"device_id": "den"}})
    now = datetime(2026, 12, 6, 0, 30, tzinfo=timezone.utc)
    result = CardRenderer(96, TZ).render(card, FakeHaView(connected=False), now, image=None, tile=fake_tile,
                                         map_tiles=MapTiles(), api_key=None)
    assert result is still
    assert drawn == [(EventSpec(name="Robin", age=7, player="den"), None, 96)]
