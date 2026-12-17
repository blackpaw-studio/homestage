"""Delivery layout ops against the C · Lock Screen mockup's measured text runs."""

import json
from pathlib import Path

import pytest

from director.card.delivery_layout import (
    MARGIN,
    PHASE_LABELS,
    STAGE,
    DeliveryContent,
    layout_delivery,
)
from director.card.header.tokens import RESERVE
from director.card.header.type import CAP
from director.card.layout import GOLD, TEXT, TEXT2, Rect, Text
from director.card.render import measure

SPEC = json.loads((Path(__file__).parent / "fixtures/cards/type-spec-c.json").read_text())
ATTRIBUTION = "© Mapbox © OpenStreetMap"
# the mockup's data
SAMPLE = {
    "prep": DeliveryContent(phase="preparing", detail="Corner Noodle Bar", minutes=36,
                            eta="7:46 PM", pin="31", attribution=ATTRIBUTION),
    "pick": DeliveryContent(phase="picking_up", detail="Corner Noodle Bar", minutes=30,
                            eta="7:46 PM", pin="31", attribution=ATTRIBUTION),
    "otw": DeliveryContent(phase="on_the_way", detail="From Corner Noodle Bar", minutes=16,
                           eta="7:46 PM", pin="31", attribution=ATTRIBUTION),
    "near": DeliveryContent(phase="nearby", detail="0.9 km away", minutes=4, eta="7:46 PM",
                            pin="31", attribution=ATTRIBUTION),
    "door": DeliveryContent(phase="at_door", detail=None, minutes=0, eta="7:46 PM", pin="31",
                            attribution=ATTRIBUTION),
}
FRAME = 1088


def rgb(hex_color: str) -> str:
    return f"rgb({int(hex_color[1:3], 16)}, {int(hex_color[3:5], 16)}, {int(hex_color[5:7], 16)})"


def texts(ops) -> list[Text]:
    return [op for op in ops if isinstance(op, Text)]


@pytest.mark.parametrize("key", ["prep", "otw", "near", "door"])
def test_every_text_run_matches_the_mockup(key):
    ops = texts(layout_delivery(SAMPLE[key], measure))
    want = SPEC[f"c-lockscreen/{key}"][1:]  # the mockup's first run is its clock; the shared header draws that now
    assert sorted(op.s for op in ops) == sorted(r["text"].replace(" ", " ") for r in want)
    for run in want:
        op = next(o for o in ops if o.s == run["text"])
        assert op.align == "left"
        assert (op.size, op.weight, rgb(op.color)) == (run["px"], int(run["weight"]), run["color"]), op
        assert abs(op.x - run["x"]) <= 1, (op.s, op.x, run["x"])
        assert abs(op.base - run["baseline"]) <= 1, (op.s, op.base, run["baseline"])


@pytest.mark.parametrize("key", ["prep", "otw", "near", "door"])
def test_nothing_is_drawn_in_the_shared_header_band(key):
    assert all(op.base - CAP * op.size >= RESERVE for op in texts(layout_delivery(SAMPLE[key], measure)))


@pytest.mark.parametrize("key,lit", [("prep", 1), ("pick", 2), ("otw", 3), ("near", 4), ("door", 5)])
def test_the_stage_bar_has_five_steps_and_lights_up_to_the_current_one(key, lit):
    rects = [op for op in layout_delivery(SAMPLE[key], measure) if isinstance(op, Rect)]
    assert len(rects) == 5
    seg = (STAGE.w - 4 * STAGE.gap) / 5
    for i, r in enumerate(rects):
        assert (r.x, r.y, r.w, r.h, r.r) == pytest.approx((64 + i * (seg + 10), FRAME - 56 - 12, seg, 12, 6))
        assert r.fill == (GOLD if i < lit else STAGE.track)


def right_edge(op: Text) -> float:
    return op.x + measure(op.s, op.size, op.weight)


def test_a_long_restaurant_name_ellipsizes_to_the_width_left():
    long = "The Extraordinarily Long Named Neighbourhood Diner & Grill"
    ops = texts(layout_delivery(SAMPLE["prep"].__class__(**{**SAMPLE["prep"].__dict__, "detail": long}), measure))
    detail = next(o for o in ops if o.s.startswith(" · "))
    assert detail.s.endswith("…") and right_edge(detail) <= FRAME - MARGIN


def test_in_nearby_the_detail_stops_short_of_the_pin_label():
    long = "From The Extraordinarily Long Named Neighbourhood Diner"
    content = DeliveryContent(**{**SAMPLE["near"].__dict__, "detail": long})
    ops = texts(layout_delivery(content, measure))
    detail = next(o for o in ops if o.s.startswith(" · "))
    pin_label = next(o for o in ops if o.s == "PIN")
    assert detail.s.endswith("…") and right_edge(detail) < pin_label.x


def test_no_eta_hides_the_hero_and_arrival_and_promotes_the_status():
    content = DeliveryContent(**{**SAMPLE["otw"].__dict__, "minutes": None, "eta": None})
    ops = texts(layout_delivery(content, measure))
    strings = [o.s for o in ops]
    assert "min" not in strings and not any(s.startswith("Arrives") for s in strings)
    hero = next(o for o in ops if o.s == PHASE_LABELS["on_the_way"])
    assert hero.size > 100 and hero.base == pytest.approx(889, abs=1)


def test_a_passed_eta_shows_now_and_was_due():
    content = DeliveryContent(**{**SAMPLE["otw"].__dict__, "minutes": 0})
    strings = [o.s for o in texts(layout_delivery(content, measure))]
    assert "Now" in strings and "Was due 7:46 PM" in strings and "min" not in strings


def test_nearby_without_a_pin_keeps_the_plain_hero():
    content = DeliveryContent(**{**SAMPLE["near"].__dict__, "pin": None})
    strings = [o.s for o in texts(layout_delivery(content, measure))]
    assert "PIN" not in strings and "4" in strings and "min" in strings


def test_at_the_door_without_a_pin_says_the_courier_is_here():
    content = DeliveryContent(**{**SAMPLE["door"].__dict__, "pin": None})
    ops = texts(layout_delivery(content, measure))
    hero = next(o for o in ops if o.s == "Your courier is here")
    assert hero.size >= 72 and "PIN" not in [o.s for o in ops]
    assert MARGIN <= hero.x and right_edge(hero) <= FRAME - MARGIN


def test_no_map_drops_the_attribution():
    content = DeliveryContent(**{**SAMPLE["otw"].__dict__, "attribution": None})
    assert ATTRIBUTION not in [o.s for o in texts(layout_delivery(content, measure))]



def test_picking_up_shows_its_label_untruncated_and_the_detail_after_it():
    ops = texts(layout_delivery(SAMPLE["pick"], measure))
    assert PHASE_LABELS["picking_up"] == "Picking up"
    label = next(o for o in ops if o.s == "Picking up")
    detail = next(o for o in ops if o.s.endswith("Corner Noodle Bar"))
    assert right_edge(label) <= detail.x + 1 and right_edge(detail) <= FRAME - MARGIN
