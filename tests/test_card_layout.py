"""The card layout decision and its geometry (a port of the original design mockup)."""

import itertools

import pytest

from director.card.header.tokens import BODY_TOP, RESERVE
from director.card.layout import (
    DESIGN,
    CardContent,
    FieldView,
    Picture,
    Rect,
    Text,
    decide,
    layout_card,
)
from director.rules import Card, CardField, CardMap


SCALE = DESIGN / 1088  # design units per frame px


def measure(s: str, size: float, weight: int) -> float:
    """A stand-in for font metrics: proportional to length, size and weight."""
    return len(s) * size * (0.5 + (weight - 500) / 2000)


def card(n_fields=3, highlight=0, image=True, tracker=True) -> Card:
    fields = tuple(CardField(label=f"Field {i}", entity_id=f"sensor.f{i}") for i in range(n_fields))
    return Card(title="Delivery", fields=fields, highlight_field=highlight if n_fields else None,
                image_entity="image.courier" if image else None,
                map=CardMap(tracker_entity="device_tracker.courier") if tracker else None)


def content(**kw) -> CardContent:
    base = dict(title="Delivery", fields=(FieldView("PIN", "4471"), FieldView("ETA", "7:42 PM · in 12 min"),
                                          FieldView("Status", "On the way")),
                highlight=0, lead=1, image=True, map=True, waiting=False)
    return CardContent(**{**base, **kw})


# ---- the decision ----------------------------------------------------------------------------

def test_a_configured_map_with_coordinates_and_usable_tiles_shows_the_map():
    c = decide(card(), ["4471", "x", "y"], has_coords=True, map_usable=True, has_image=True, ha_connected=True)
    assert c.variant == "map" and c.map and c.image and c.highlight == 0


def test_a_map_without_coordinates_falls_back_to_no_map():
    c = decide(card(), ["4471", "x", "y"], has_coords=False, map_usable=True, has_image=True, ha_connected=True)
    assert c.variant == "no_map"


def test_a_keyed_template_without_a_key_falls_back_to_no_map():
    c = decide(card(), ["4471", "x", "y"], has_coords=True, map_usable=False, has_image=True, ha_connected=True)
    assert c.variant == "no_map"


def test_no_map_configured_is_no_map():
    c = decide(card(tracker=False), ["1", "2", "3"], has_coords=True, map_usable=True, has_image=False,
               ha_connected=True)
    assert c.variant == "no_map" and not c.image


def test_a_hidden_highlight_field_gets_no_slot():
    c = decide(card(), [None, "x", "y"], has_coords=True, map_usable=True, has_image=True, ha_connected=True)
    assert c.highlight is None
    ops = layout_card(c, measure)
    assert not any(isinstance(op, Rect) for op in ops)
    assert all(op.s != "Field 0" for op in ops if isinstance(op, Text))


def test_ha_disconnected_is_waiting_with_title_and_no_image():
    c = decide(card(), [None] * 3, has_coords=False, map_usable=True, has_image=True, ha_connected=False)
    assert c.variant == "waiting"
    ops = layout_card(c, measure)
    texts = [op.s for op in ops if isinstance(op, Text)]
    assert texts == ["Delivery", "Waiting for Home Assistant"]
    assert not any(isinstance(op, Picture) for op in ops)


# ---- the lead line -----------------------------------------------------------------------------

def test_the_lead_is_the_first_visible_timed_field_that_is_not_the_highlight():
    def lead(values, timed, highlight=0):
        c = decide(card(n_fields=4, highlight=highlight), values, has_coords=True, map_usable=True,
                   has_image=True, ha_connected=True, timed=timed)
        return c.lead

    assert lead(["1", "2", "3", "4"], [False, False, True, True]) == 2
    assert lead(["1", "2", None, "4"], [False, False, True, True]) == 3  # hidden: the next one leads
    assert lead(["1", "2", "3", "4"], [True, False, False, False]) is None  # the highlight never leads
    assert lead(["1", "2", "3", "4"], [False] * 4) is None
    assert lead(["1", "2", "3", "4"], ()) is None


# ---- geometry --------------------------------------------------------------------------------

def test_the_map_takes_about_40_percent_and_the_highlight_tile_sits_beside_it():
    ops = layout_card(content(), measure)
    (map_op,) = [op for op in ops if isinstance(op, Picture) and op.kind == "map"]
    (slot,) = [op for op in ops if isinstance(op, Rect)]
    assert (map_op.x, map_op.y, map_op.r) == (72, BODY_TOP * SCALE, 56)
    assert 0.3 <= map_op.h / DESIGN <= 0.4  # still a large map: the header only costs it a little
    stack = [op for op in ops if isinstance(op, Text) and op.base > map_op.y + map_op.h]
    assert stack and max(op.base for op in stack) >= DESIGN * 0.85  # the text stack fills the card down to its foot
    assert (slot.y, slot.h, slot.fill) == (map_op.y, map_op.h, "#1c1c1f")
    assert slot.x > map_op.x + map_op.w and slot.x + slot.w == DESIGN - 72
    (image,) = [op for op in ops if isinstance(op, Picture) and op.kind == "image"]
    assert image.x == 72 and image.y > map_op.y + map_op.h


def test_without_a_highlight_the_map_spans_the_full_width():
    ops = layout_card(content(highlight=None, lead=0), measure)
    (map_op,) = [op for op in ops if isinstance(op, Picture) and op.kind == "map"]
    assert (map_op.x, map_op.w) == (72, DESIGN - 2 * 72)
    assert not any(isinstance(op, Rect) for op in ops)


def test_the_highlight_value_sits_on_the_slot_bottom_minus_padding():
    for variant in (True, False):
        ops = layout_card(content(map=variant), measure)
        (slot,) = [op for op in ops if isinstance(op, Rect)]
        value = next(op for op in ops if isinstance(op, Text) and op.s == "4471")
        pad = value.x - slot.x
        assert value.base == slot.y + slot.h - pad and value.weight == 700


def test_the_no_map_layout_uses_the_full_frame_and_bottom_slot():
    ops = layout_card(content(map=False), measure)
    (slot,) = [op for op in ops if isinstance(op, Rect)]
    assert (slot.x, slot.w, slot.y + slot.h) == (120, 1920, DESIGN - 120)
    (image,) = [op for op in ops if isinstance(op, Picture)]
    assert (image.x, image.y) == (120, pytest.approx(BODY_TOP * SCALE))


def _sizes(ops, lead="7:42"):
    texts = [op for op in ops if isinstance(op, Text)]
    title = next(op.size for op in texts if op.s == "Delivery")
    lead_size = next(op.size for op in texts if op.s.startswith(lead))
    pin = next(op.size for op in texts if op.s == "4471")
    values = [op.size for op in texts if op.weight == 600 and not op.s.startswith(lead)]
    labels = [op.size for op in texts if op.weight == 500]
    return title, lead_size, pin, values, labels


@pytest.mark.parametrize("variant", [True, False])
def test_text_first_hierarchy_lead_then_highlight_then_values_then_title(variant):
    title, lead, pin, values, labels = _sizes(layout_card(content(map=variant), measure))
    assert lead > pin > max(values) and min(values) > title
    assert max(labels) < min(values) / 2  # quiet labels


def test_the_lead_is_about_three_times_and_values_about_twice_the_old_map_card():
    # The old map card: values 72, title 80, highlight up to 240.
    ops = layout_card(content(fields=(FieldView("PIN", "31"), FieldView("ETA", "7:46 PM"),
                                      FieldView("Status", "Ready")), title="Order"), measure)
    texts = [op for op in ops if isinstance(op, Text)]
    assert next(op.size for op in texts if op.s == "7:46 PM") >= 3 * 72
    assert next(op.size for op in texts if op.s == "Ready") >= 2 * 72


def test_the_no_map_layout_scales_up_to_fill_the_card():
    short = (FieldView("PIN", "4471"), FieldView("ETA", "7:42 PM"), FieldView("Status", "On the way"))
    _, map_lead, _, map_values, _ = _sizes(layout_card(content(fields=short), measure), lead="7:42")
    _, lead, _, values, _ = _sizes(layout_card(content(fields=short, map=False), measure), lead="7:42")
    assert lead >= map_lead and min(values) > max(map_values)


def test_short_fields_share_rows_in_their_configured_order_when_a_row_each_would_not_fit():
    fields = tuple(FieldView(c.upper(), c * 2) for c in "abcdef")
    ops = layout_card(content(fields=fields, highlight=None, lead=1), measure)
    values = [op for op in ops if isinstance(op, Text) and op.weight == 600 and not op.s.startswith("bb")]
    assert [v.s for v in values] == ["aa", "cc", "dd", "ee", "ff"]
    assert len({v.base for v in values}) < len(values)  # some share a row
    row = [v for v in values if v.base == values[0].base]
    assert [v.x for v in row] == sorted(v.x for v in row)


def test_few_fields_take_a_row_each_when_the_height_allows():
    fields = (FieldView("ETA", "7:42 PM · in 12 min"), FieldView("Status", "Ready"), FieldView("PIN", "31"))
    ops = layout_card(content(fields=fields, highlight=None, lead=0, map=False), measure)
    values = [op for op in ops if isinstance(op, Text) and op.s in ("Ready", "31")]
    assert values[0].x == values[1].x and values[0].base < values[1].base


def test_under_the_map_the_stack_compresses_before_it_overflows():
    """The map keeps most of its height, so the text stack below it has less room than a map-less card: two
    short values share a row instead of dropping a row each, and nothing runs past the foot margin."""
    fields = (FieldView("ETA", "7:42 PM · in 12 min"), FieldView("Status", "Ready"), FieldView("PIN", "31"))
    ops = layout_card(content(fields=fields, highlight=None, lead=0), measure)
    values = [op for op in ops if isinstance(op, Text) and op.s in ("Ready", "31")]
    assert len(values) == 2 and values[0].base == values[1].base
    assert max(b[3] for _, b in _boxes(ops)) <= DESIGN - 72


def test_without_a_tile_no_map_values_grow_to_fill_the_card_but_stay_well_below_the_lead():
    fields = (FieldView("Status", "Heading out"), FieldView("ETA", "7:46 PM"), FieldView("From", "Diner"),
              FieldView("PIN", "31"))
    ops = layout_card(content(fields=fields, highlight=None, lead=1, map=False), measure)
    texts = {op.s: op for op in ops if isinstance(op, Text)}
    assert texts["Heading out"].size <= 0.8 * texts["7:46 PM"].size
    assert texts["31"].size == texts["Heading out"].size  # an ordinary field
    assert max(op.base for op in texts.values()) >= DESIGN * 2 / 3  # no empty bottom third


# ---- the shared header -----------------------------------------------------------------------------

CAP = 0.73  # the face's cap height as a share of its size


def _ink_top(op) -> float:
    return op.base - CAP * op.size if isinstance(op, Text) else op.y


@pytest.mark.parametrize("kw", [dict(), dict(map=False), dict(waiting=True), dict(image=False), dict(map=False, image=False)])
def test_the_body_starts_at_214_under_the_shared_header(kw):
    ink = min(_ink_top(op) for op in layout_card(content(**kw), measure))
    assert RESERVE * SCALE <= ink
    assert ink == pytest.approx(BODY_TOP * SCALE, abs=1e-6)


@pytest.mark.parametrize("kw", [dict(), dict(map=False), dict(waiting=True), dict(image=False)])
def test_the_card_draws_no_clock_of_its_own(kw):
    ops = layout_card(content(**kw), measure)
    assert all(op.align != "right" for op in ops if isinstance(op, Text))
    assert "clock" not in CardContent.__dataclass_fields__


def test_the_title_has_the_whole_row_to_itself():
    title = "Dinner from the noodle place is here"
    wide = next(op.size for op in layout_card(content(title=title, map=False, image=False), measure)
                if isinstance(op, Text) and op.weight == 700 and op.s[:6] == title[:6])
    assert wide >= 80  # not shrunk to leave room for a clock


LONG = "Corner Noodle Bar (Harbor Heights)"


@pytest.mark.parametrize("variant", [True, False])
@pytest.mark.parametrize("value", [LONG, LONG * 3])
def test_a_long_value_shrinks_or_ellipsizes_and_never_leaves_its_row(variant, value):
    fields = (FieldView("PIN", "31"), FieldView("ETA", "7:46 PM · in 36 min"), FieldView("Status", "Heading to store"),
              FieldView("From", value), FieldView("Courier", "Angela"))
    ops = layout_card(content(fields=fields, lead=1, map=variant), measure)
    texts = [op for op in ops if isinstance(op, Text)]
    shown = next(op for op in texts if op.weight == 600 and op.s.startswith(value[:6]))
    assert shown.s == value or shown.s.endswith("…")
    # A long value ellipsizes instead of dragging every field down a step.
    short = layout_card(content(fields=(*fields[:3], FieldView("From", "Diner"), fields[4]), lead=1, map=variant),
                        measure)
    status = next(op.size for op in texts if op.s == "Heading to store")
    assert status == next(op.size for op in short if isinstance(op, Text) and op.s == "Heading to store")
    assert shown.size == status
    boxes = list(_boxes(ops))
    for op, (x0, y0, x1, y1) in boxes:
        assert 0 <= x0 and 0 <= y0 and x1 <= DESIGN - 72 and y1 <= DESIGN, op
    texts = [b for op, b in boxes if isinstance(op, Text)]
    for a, b in itertools.combinations(texts, 2):
        assert not _overlap(a, b)


def test_the_waiting_dots_and_line_follow_design_md():
    ops = layout_card(content(waiting=True), measure)
    dots = [op for op in ops if op.__class__.__name__ == "Dot"]
    assert [d.x for d in dots] == [DESIGN / 2 - 48 - 12, DESIGN / 2 - 12, DESIGN / 2 + 48 - 12]
    line = next(op for op in ops if isinstance(op, Text) and op.s == "Waiting for Home Assistant")
    assert line.align == "center" and line.x == DESIGN / 2 and line.size == 80


def test_a_long_title_ellipsizes_on_one_line_in_the_map_layout():
    ops = layout_card(content(title="x" * 60), measure)
    title = next(op for op in ops if isinstance(op, Text) and op.weight == 700 and op.s.startswith("x"))
    assert title.s.endswith("…")


def test_a_long_title_wraps_to_two_lines_in_the_no_map_layout():
    words = "Dinner from the noodle place on Fifth Avenue is nearly here"
    ops = layout_card(content(title=words, map=False, image=False), measure)
    lines = [op for op in ops if isinstance(op, Text) and op.weight == 700 and op.size in (88, 72)]
    assert len(lines) == 2 and " ".join(op.s for op in lines).rstrip("…") in words


def _boxes(ops):
    """Each op's bounding box in design units (text: line box from the baseline)."""
    for op in ops:
        if isinstance(op, Text):
            width = measure(op.s, op.size, op.weight)
            left = {"left": op.x, "center": op.x - width / 2, "right": op.x - width}[op.align]
            yield op, (left, op.base - 0.96 * op.size, left + width, op.base + 0.24 * op.size)
        elif isinstance(op, (Rect, Picture)):
            yield op, (op.x, op.y, op.x + op.w, op.y + op.h)


def _overlap(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


@pytest.mark.parametrize("n_fields", range(9))
@pytest.mark.parametrize("variant", ["map", "no_map"])
@pytest.mark.parametrize("highlight", [None, 0])
def test_slots_stay_inside_the_frame_and_never_overlap(n_fields, variant, highlight):
    fields = tuple(FieldView(f"Label {i}", f"Value number {i}") for i in range(n_fields))
    c = content(fields=fields, highlight=highlight if n_fields else None, lead=1 if n_fields > 1 else None,
                map=variant == "map")
    boxes = list(_boxes(layout_card(c, measure)))
    for _, (x0, y0, x1, y1) in boxes:
        assert 0 <= x0 and 0 <= y0 and x1 <= DESIGN and y1 <= DESIGN
    slot = next((b for op, b in boxes if isinstance(op, Rect)), None)
    texts = [(op, b) for op, b in boxes if isinstance(op, Text)]
    for (a, ba), (b, bb) in itertools.combinations(texts, 2):
        assert not _overlap(ba, bb), (a.s, b.s)
    pictures = [b for op, b in boxes if isinstance(op, Picture)]
    for op, box in texts:
        for pic in pictures:
            assert not _overlap(box, pic), op.s
        inside_slot = slot is not None and box[0] >= slot[0] and box[2] <= slot[2] and box[1] >= slot[1]
        if slot is not None and not inside_slot:
            assert not _overlap(box, slot), op.s
