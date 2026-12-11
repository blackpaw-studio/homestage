"""The progress layout's invariants, on a fake measure (every glyph is half its size wide)."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from director.card.delivery_layout import FRAME, MARGIN, STAGE
from director.card.header.tokens import RESERVE
from director.card.header.type import CAP
from director.card.layout import GOLD, TEXT, TEXT2, Rect, Text
from director.card.np_layout import BAR_Y, TIMES
from director.card.progress_layout import HEADER_H, HEADER_TOP, HERO_BASE, layout_progress, snapshot_chip
from director.card.progress_state import ProgressContent

RIGHT = FRAME - MARGIN
LONG = "Extraordinarily long programme name that cannot possibly fit on one line " * 3


def measure(s: str, size: float, weight: int) -> float:
    return len(s) * size / 2


def content(**kw) -> ProgressContent:
    base = dict(title="Laundry", hero="Done 7:48 PM", details=("Rinse", "Cottons Eco", "40 °C"),
                fraction=0.64, elapsed="32 min", remaining="−18 min", done=False)
    return ProgressContent(**{**base, **kw})


def texts(ops) -> dict[str, Text]:
    return {op.s: op for op in ops if isinstance(op, Text)}


def extent(op: Text) -> float:
    return op.x + measure(op.s, op.size, op.weight)


@pytest.mark.parametrize("hero", ["Done 7:48 PM", "Time left 7:48 PM", "Estimated finish time 12:48 PM", LONG])
def test_the_hero_stays_on_one_line_inside_the_margins(hero):
    (op,) = [o for o in layout_progress(content(hero=hero), measure) if isinstance(o, Text) and o.base == HERO_BASE]
    assert op.x == MARGIN and extent(op) <= RIGHT


def test_a_hero_that_fits_keeps_the_largest_size_and_a_long_one_shrinks():
    biggest = lambda hero: max(o.size for o in layout_progress(content(hero=hero), measure)
                               if isinstance(o, Text) and o.base == HERO_BASE)
    assert biggest("Done 7:48 PM") == 136
    assert biggest("Estimated finish time 12:48 PM") < 136


def test_the_hero_baseline_never_moves_with_its_size():
    base = lambda hero: [o.base for o in layout_progress(content(hero=hero), measure)
                         if isinstance(o, Text) and o.base == HERO_BASE][0]
    assert base("Done 7:48 PM") == base("Estimated finish time 12:48 PM")


def test_the_detail_line_is_one_ellipsized_line_inside_the_margins():
    ops = layout_progress(content(details=("Rinse", LONG)), measure)
    detail = [o for o in ops if isinstance(o, Text) and o.size == 56 and o.color in (TEXT, TEXT2) and o.s != "Laundry"]
    assert len({o.base for o in detail}) == 1 and max(extent(o) for o in detail) <= RIGHT
    assert detail[-1].s.endswith("…")


def test_the_first_detail_is_white_and_the_rest_are_grey():
    ops = texts(layout_progress(content(), measure))
    assert ops["Rinse"].color == TEXT
    assert ops[" · Cottons Eco · 40 °C"].color == TEXT2


def test_a_first_detail_that_overflows_alone_drops_the_rest():
    ops = layout_progress(content(details=(LONG, "Eco")), measure)
    assert all(" · Eco" not in o.s for o in ops if isinstance(o, Text))
    first = [o for o in ops if isinstance(o, Text) and o.s.endswith("…") and o.size == 56 and o.color == TEXT]
    assert first and extent(first[0]) <= RIGHT


def test_no_details_draws_no_detail_line():
    ops = layout_progress(content(details=()), measure)
    assert not [o for o in ops if isinstance(o, Text) and o.size == 56 and o.s != "Laundry"]


def test_a_known_fraction_draws_the_track_the_gold_fill_and_both_times():
    ops = layout_progress(content(), measure)
    track, fill = [o for o in ops if isinstance(o, Rect)]
    assert (track.x, track.y, track.w) == (STAGE.x, BAR_Y, STAGE.w) and track.fill != GOLD
    assert fill.fill == GOLD and fill.x == STAGE.x and fill.w == pytest.approx(STAGE.w * 0.64)
    left, right = texts(ops)["32 min"], texts(ops)["−18 min"]
    assert (left.x, left.base, left.color, left.align) == (MARGIN, TIMES.base, TEXT, "left")
    assert (right.x, right.base, right.color, right.align) == (RIGHT, TIMES.base, TEXT2, "right")


def test_no_fraction_draws_no_bar_and_the_remaining_time_sits_right_aligned_on_its_own():
    ops = layout_progress(content(fraction=None, elapsed=None), measure)
    assert not [o for o in ops if isinstance(o, Rect)]
    right = texts(ops)["−18 min"]
    assert (right.x, right.base, right.align) == (RIGHT, TIMES.base, "right")
    assert "32 min" not in texts(ops)


def test_an_empty_bar_draws_no_fill_and_a_tiny_fill_is_never_narrower_than_the_bar_is_tall():
    assert len([o for o in layout_progress(content(fraction=0.0), measure) if isinstance(o, Rect)]) == 1
    fill = [o for o in layout_progress(content(fraction=0.001), measure) if isinstance(o, Rect)][1]
    assert fill.w >= STAGE.h


def test_done_fills_the_whole_track_and_the_right_label_says_done():
    ops = layout_progress(content(fraction=1.0, remaining="Done", done=True), measure)
    fill = [o for o in ops if isinstance(o, Rect)][1]
    assert fill.w == STAGE.w
    assert texts(ops)["Done"].align == "right"


def test_the_title_stands_alone_from_the_left_margin_below_the_shared_header():
    ops = layout_progress(content(title=LONG), measure)
    assert all(o.base - CAP * o.size >= RESERVE for o in ops if isinstance(o, Text))
    title = [o for o in ops if isinstance(o, Text) and o.color == TEXT2 and o.size == 56 and o.base < 700][0]
    assert title.x == MARGIN and extent(title) <= RIGHT
    assert HEADER_TOP + HEADER_H < 760  # the header row sits above the hero's baseline


# ---- the snapshot chip -------------------------------------------------------------------------

TAKEN = datetime(2026, 12, 6, 0, 29, tzinfo=timezone.utc)  # 7:29 PM in New York
NEW_YORK = ZoneInfo("America/New_York")


def test_the_snapshot_chip_names_the_local_time_of_the_fetch():
    ops = snapshot_chip(TAKEN, NEW_YORK, measure)
    assert [o.s for o in ops if isinstance(o, Text)] == ["Snapshot 7:29 PM"]


@pytest.mark.parametrize("at", [TAKEN, datetime(2026, 12, 6, 12, 5, tzinfo=timezone.utc)])
def test_the_snapshot_chip_sits_on_the_right_margin_clear_of_the_header_row_and_holds_its_text(at):
    ops = snapshot_chip(at, NEW_YORK, measure)
    (pill,) = [o for o in ops if isinstance(o, Rect)]
    (label,) = [o for o in ops if isinstance(o, Text)]
    assert pill.x + pill.w == RIGHT
    assert pill.y + pill.h < HEADER_TOP
    assert pill.x <= label.x and extent(label) <= pill.x + pill.w
    assert pill.y <= label.base - label.size * 0.73 and label.base <= pill.y + pill.h


def test_the_layout_never_emits_an_icon():
    from director.card.np_layout import Icon

    assert not [o for o in layout_progress(content(), measure) if isinstance(o, Icon)]
