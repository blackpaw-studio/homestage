"""Header type primitives: tabular figures and the cap-centred colon, which Pillow's basic layout can't apply."""

from __future__ import annotations

from PIL import Image, ImageDraw

from director.card.fonts import SEMIBOLD, load_font
from director.card.header.type import CAP, COLON_RAISE, ellipsize, figure_w, measure, numeric, numeric_w

PX = 110
LIFT_TOLERANCE = 0.02  # em: the colon's ink may sit this far off cap centre (glyph shape, not layout)


def test_every_digit_cell_has_the_same_advance() -> None:
    cells = {c: numeric_w(c, PX, SEMIBOLD) for c in "0123456789"}
    assert len(set(cells.values())) == 1


def test_times_with_different_digits_are_equally_wide() -> None:
    assert numeric_w("12:41", PX, SEMIBOLD) == numeric_w("10:00", PX, SEMIBOLD)


def test_proportional_runs_keep_each_digits_own_advance() -> None:
    assert numeric_w("11", PX, SEMIBOLD, tabular=False) < numeric_w("00", PX, SEMIBOLD, tabular=False)


def test_the_colon_is_lifted_to_cap_centre() -> None:
    glyphs = numeric(0, 200, PX, SEMIBOLD, "10:00")
    colon = next(g for g in glyphs if g.char == ":")
    canvas = Image.new("L", (400, 400), 0)
    ImageDraw.Draw(canvas).text((200, colon.base), ":", font=load_font(SEMIBOLD, PX), fill=255, anchor="ms")
    top, bottom = canvas.getbbox()[1], canvas.getbbox()[3]
    ink_centre = (top + bottom) / 2
    cap_centre = 200 - CAP * PX / 2
    assert abs(ink_centre - cap_centre) <= LIFT_TOLERANCE * PX
    assert colon.base == 200 - PX * COLON_RAISE


def test_digits_sit_on_the_baseline_and_are_centred_in_their_cells() -> None:
    cell = figure_w(PX, SEMIBOLD)
    glyphs = numeric(100, 140, PX, SEMIBOLD, "12")
    assert [g.base for g in glyphs] == [140, 140]
    assert [g.x for g in glyphs] == [100 + cell / 2, 100 + cell * 1.5]


def test_anchors_place_the_run_by_its_left_middle_or_right() -> None:
    w = numeric_w("9:14", PX, SEMIBOLD)
    starts = {a: numeric(500, 140, PX, SEMIBOLD, "9:14", anchor=a)[0].x for a in "lmr"}
    cell = figure_w(PX, SEMIBOLD)
    assert starts["l"] == 500 + cell / 2
    assert starts["m"] == 500 - w / 2 + cell / 2
    assert starts["r"] == 500 - w + cell / 2


def test_ellipsize_leaves_short_text_and_fits_long_text() -> None:
    assert ellipsize("Open", 44, SEMIBOLD, 400) == "Open"
    long = ellipsize("A very long garage door title", 44, SEMIBOLD, 200)
    assert long.endswith("…") and measure(long, 44, SEMIBOLD) <= 200


def test_ellipsize_measures_a_logarithmic_number_of_times_however_long_the_text(monkeypatch):
    from director.card.header import type as header_type

    calls = []
    real = header_type.measure
    monkeypatch.setattr(header_type, "measure", lambda s, px, weight: calls.append(len(s)) or real(s, px, weight))
    out = header_type.ellipsize("W" * 20000, 52, 600, 400)
    assert out.endswith("…")
    assert len(calls) < 40  # the old trim-one-character loop measured once per character
