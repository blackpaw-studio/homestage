"""The briefing card's pictures: the weather icons, the sunrise and sunset marks, and the day chart."""

from __future__ import annotations

import pytest
from PIL import Image, ImageChops

from director.card.briefing_chart import FIRST_HOUR, LAST_HOUR, Plot, chart
from director.card.briefing_icons import ICONS, icon, icon_box, sun_mark, sun_mark_box
from director.card.header.shapes import SS, D, L, Logo, P, R, T, mask, paint, rgb
from director.card.header.tokens import BLUE
from director.card.layout import BG, TEXT

EDGE = 1  # px: an antialiased edge spreads into the next pixel
VISIBLE = 8  # levels of 255: the resampling filter also rings faintly a few pixels out, which nobody can see
SIDE = 400
PLOT = Plot(x0=60, x1=340, top=100, h=112, line_w=6)
HOURS = range(FIRST_HOUR, LAST_HOUR + 1)
RAMP = tuple((float(h), 40.0 + h) for h in HOURS)
WET = tuple((float(h), 100) for h in range(FIRST_HOUR, LAST_HOUR))


def ink(prims) -> tuple[int, int, int, int] | None:
    """The box round every pixel that `prims` visibly change on the card's background."""
    blank = Image.new("RGBA", (SIDE, SIDE), (*rgb(BG), 255))
    band = blank.copy()
    paint(band, prims, ss=4)
    change = ImageChops.difference(band.convert("RGB"), blank.convert("RGB"))
    return change.point(lambda v: v if v > VISIBLE else 0).getbbox()


def assert_inside(prims, box) -> None:
    x, y, w, h = box
    left, top, right, bottom = ink(prims)
    assert left >= x - EDGE and top >= y - EDGE
    assert right <= x + w + EDGE and bottom <= y + h + EDGE


def line_of(prims) -> L:
    return next(p for p in prims if isinstance(p, L) and p.color == TEXT)


def bars_of(prims) -> list[R]:
    return [p for p in prims if isinstance(p, R)]


def dots_of(prims) -> list[D]:
    return [p for p in prims if isinstance(p, D) and p.color == TEXT]


def height_at(line: L, x: float) -> float:
    return min(line.pts, key=lambda p: abs(p[0] - x))[1]


# ---- the painter's sampling ---------------------------------------------------------------------------------

SHAPES = (T(5, 40, 30, 600, TEXT, "8"), R(40, 5, 30, 20, 6, TEXT), D(60, 60, 30, TEXT),
          P(((5, 60), (30, 60), (15, 85)), TEXT), L(((5, 95), (90, 88)), 3, TEXT),
          Logo(80, 40, 20, "logo", Image.new("RGBA", (200, 200), "#ffffff")))


@pytest.mark.parametrize("shape", SHAPES, ids=lambda p: type(p).__name__)
def test_finer_sampling_keeps_a_shape_in_place(shape):
    default, fine = mask([shape], (100, 100)), mask([shape], (100, 100), ss=2 * SS)

    assert fine.size == default.size
    assert all(abs(a - b) <= EDGE for a, b in zip(fine.getbbox(), default.getbbox(), strict=True))


def test_finer_sampling_smooths_a_thin_slope():
    slope = [L(((5, 20), (95, 30)), 2, TEXT)]

    def shades(ss):
        return len(mask(slope, (100, 50), ss=ss).getcolors())

    assert shades(2 * SS) > shades(SS)


# ---- icons --------------------------------------------------------------------------------------------------

def test_there_is_an_icon_for_every_condition():
    assert set(ICONS) == {"sun", "moon", "partly", "cloud", "fog", "rain", "storm", "snow"}


@pytest.mark.parametrize("size", (58, 108))
@pytest.mark.parametrize("name", ICONS)
def test_an_icon_stays_inside_its_box(name, size):
    assert_inside(icon(name, 200, 200, size), icon_box(200, 200, size))


@pytest.mark.parametrize("rising", (True, False), ids=("sunrise", "sunset"))
def test_a_sun_mark_stays_inside_its_box(rising):
    assert_inside(sun_mark(200, 200, 44, rising), sun_mark_box(200, 200, 44))


def test_sunrise_and_sunset_marks_differ():
    assert sun_mark(200, 200, 44, True) != sun_mark(200, 200, 44, False)


# ---- the day chart ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("now", (None, 6.0, 14.0, 22.0))
@pytest.mark.parametrize("bars", ((), WET), ids=("dry", "wet"))
@pytest.mark.parametrize("temps", (RAMP, tuple((h, -t) for h, t in RAMP)), ids=("rising", "falling"))
def test_a_chart_stays_inside_its_box(temps, bars, now):
    assert_inside(chart(temps, bars, now, PLOT), PLOT.box)


def test_rain_bars_never_touch_the_temperature_line():
    prims = chart(RAMP, WET, None, PLOT)

    line = line_of(prims)
    lowest_ink = max(y for _, y in line.pts) + line.width / 2
    assert bars_of(prims)
    assert lowest_ink < min(bar.y for bar in bars_of(prims))


def test_a_dry_day_uses_the_full_height():
    def rise(bars):
        ys = [y for _, y in line_of(chart(RAMP, bars, None, PLOT)).pts]
        return max(ys) - min(ys)

    assert rise(((15.0, 19),)) == rise(())
    assert rise(()) > PLOT.h / 2 > rise(((15.0, 20),))


def test_a_likelier_hour_has_a_taller_bar_standing_on_the_baseline():
    low, high = bars_of(chart(RAMP, ((9.0, 30), (15.0, 90)), None, PLOT))

    assert low.h < high.h
    assert low.y + low.h == pytest.approx(PLOT.top + PLOT.h)
    assert high.y + high.h == pytest.approx(PLOT.top + PLOT.h)


def test_a_bar_stands_within_its_own_hour():
    bar, = bars_of(chart(RAMP, ((15.0, 80),), None, PLOT))

    assert PLOT.hour_x(15) < bar.x < bar.x + bar.w < PLOT.hour_x(16)
    assert bar.color == BLUE


def test_bars_outside_the_day_are_left_out_and_part_hours_are_clipped():
    bars = tuple((h, 80) for h in (4.5, 5.5, 21.5, 22.0))

    first, last = bars_of(chart(RAMP, bars, None, PLOT))

    assert PLOT.x0 <= first.x < first.x + first.w <= PLOT.hour_x(6.5)
    assert PLOT.hour_x(21.5) <= last.x < last.x + last.w <= PLOT.x1


def test_flat_temperatures_draw_a_level_line():
    line = line_of(chart(tuple((h, 50.0) for h, _ in RAMP), (), None, PLOT))

    assert len({round(y, 6) for _, y in line.pts}) == 1


def test_a_missing_hour_does_not_move_the_others():
    whole = line_of(chart(RAMP, (), None, PLOT))
    gap = line_of(chart(tuple(p for p in RAMP if p[0] not in (11, 12)), (), None, PLOT))

    assert [x for x, _ in gap.pts] == pytest.approx([x for x, _ in whole.pts])
    assert [y for _, y in gap.pts] == pytest.approx([y for _, y in whole.pts])


def test_hours_off_the_clock_hour_line_up():
    half = tuple((h + 0.5, t + 0.5) for h, t in ((5.0, 45.0), *RAMP))

    on, off = (line_of(chart(t, (), None, PLOT)) for t in (RAMP, half))

    assert (off.pts[0][0], off.pts[-1][0]) == pytest.approx((PLOT.x0, PLOT.x1))
    assert height_at(off, PLOT.hour_x(14)) == pytest.approx(height_at(on, PLOT.hour_x(14)))


def test_a_line_starts_at_its_first_known_hour():
    line = line_of(chart(tuple(p for p in RAMP if p[0] >= 9), (), None, PLOT))

    assert line.pts[0][0] == pytest.approx(PLOT.hour_x(9))


def test_the_dot_sits_on_the_line_at_the_current_time():
    prims = chart(RAMP, (), 14.0, PLOT)

    dot, = dots_of(prims)
    assert dot.cx == pytest.approx(PLOT.hour_x(14))
    assert dot.cy == pytest.approx(height_at(line_of(prims), dot.cx))


@pytest.mark.parametrize("now", (None, 5.98, 22.02))
def test_no_dot_outside_the_charted_day(now):
    assert dots_of(chart(RAMP, (), now, PLOT)) == []


def test_no_dot_where_the_line_has_no_data():
    assert dots_of(chart(tuple(p for p in RAMP if p[0] >= 9), (), 7.0, PLOT)) == []


@pytest.mark.parametrize("temps", ((), RAMP[:1], ((4.0, 40.0), (5.0, 41.0), (6.0, 42.0))),
                         ids=("none", "one", "one in the day"))
def test_fewer_than_two_points_draw_nothing(temps):
    assert chart(temps, WET, 14.0, PLOT) == []
