"""The live-video panel: its layout's invariants (on a fake measure), its contrast floor, and the
RGBA overlay frame ffmpeg composites (straight alpha, the rounded mask in the strip's alpha)."""

import pytest
from PIL import Image

from director.card.delivery_layout import FRAME
from director.card.layout import BG, GOLD, TEXT, TEXT2, Rect, Text
from director.card.panel_layout import (
    HERO_SIZE, PAD, PANEL_MAX_H, PANEL_R, PANEL_TINT, PH, PW, PX, PY, layout_panel)
from director.card.panel_render import OVERLAY_SIZE, PanelRenderer
from director.card.progress_state import PanelContent
from director.card.render import _rgb, rounded_mask
from director.card.render import measure as real_measure

LONG = "Extraordinarily long programme name that cannot possibly fit on one line " * 3
LEFT, RIGHT = PX + PAD, PX + PW - PAD


def measure(s: str, size: float, weight: int) -> float:
    return len(s) * size / 2


def content(**kw) -> PanelContent:
    base = dict(clock="12:16", title="Printer", hero="Done 2:14 PM", details=("Stackable boxes", "Layer 61/270", "PLA"),
                fraction=0.38, percent="38%", remaining="−1 h 58 min")
    return PanelContent(**{**base, **kw})


def texts(ops) -> list[Text]:
    return [op for op in ops if isinstance(op, Text)]


def span(op: Text) -> tuple[float, float]:
    w = measure(op.s, op.size, op.weight)
    return {"left": (op.x, op.x + w), "right": (op.x - w, op.x), "center": (op.x - w / 2, op.x + w / 2)}[op.align]


def test_the_constants_keep_every_crop_on_even_pixels():
    assert all(v % 2 == 0 for v in (PX, PY, PW, PH, PANEL_MAX_H))
    assert (PX, PW, PY + PH) == (40, FRAME - 80, FRAME - 40) and PH == PANEL_MAX_H


@pytest.mark.parametrize("kw", [
    {},
    {"title": LONG},
    {"details": (LONG, LONG, LONG)},
    {"hero": LONG},
    {"remaining": LONG, "details": ("A", LONG)},
    {"percent": "100%", "title": LONG, "details": (LONG,)},
])
def test_every_op_stays_inside_the_panels_padding(kw):
    h, ops = layout_panel(content(**kw), measure)
    top, bottom = FRAME - 40 - h, FRAME - 40
    assert h <= PANEL_MAX_H and h % 2 == 0
    for op in ops:
        if isinstance(op, Text):
            x0, x1 = span(op)
            assert LEFT <= x0 and x1 <= RIGHT, op
            assert top + PAD <= op.base - op.size * 0.73 and op.base <= bottom - PAD + 1, op
        else:
            assert isinstance(op, Rect) and LEFT <= op.x and op.x + op.w <= RIGHT + 0.01
            assert top + PAD <= op.y and op.y + op.h <= bottom - PAD


def test_the_rows_read_title_and_detail_percent_hero_bar_then_details_and_time():
    h, ops = layout_panel(content(), measure)
    assert h == PANEL_MAX_H
    by_text = {op.s: op for op in texts(ops)}
    assert by_text["Printer"].color == TEXT and by_text[" · Stackable boxes"].color == TEXT2
    assert by_text["38%"].color == GOLD and by_text["38%"].align == "right"
    assert by_text["Done 2:14 PM"].size == HERO_SIZE
    assert by_text["Layer 61/270 · PLA"].color == TEXT2 and by_text["−1 h 58 min"].align == "right"
    row1, hero, row4 = by_text["Printer"].base, by_text["Done 2:14 PM"].base, by_text["Layer 61/270 · PLA"].base
    bars = [op for op in ops if isinstance(op, Rect)]
    assert row1 < hero < min(b.y for b in bars) < row4
    assert [b.fill for b in bars] == ["#ffffff", GOLD]


def test_without_an_end_there_is_no_hero_and_the_panel_is_shorter():
    full, _ = layout_panel(content(), measure)
    h, ops = layout_panel(content(hero=None, remaining=None), measure)
    assert h < full
    assert not any(op.size == HERO_SIZE for op in texts(ops))
    assert any(isinstance(op, Rect) for op in ops)  # the bar stays


def test_a_title_alone_is_the_smallest_panel():
    h, ops = layout_panel(content(hero=None, remaining=None, fraction=None, percent=None, details=()), measure)
    assert [op.s for op in texts(ops)] == ["Printer"] and h < PANEL_MAX_H / 2


def _lum(rgb) -> float:
    def lin(c: float) -> float:
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_grey_text_keeps_4_5_to_1_over_the_tint_on_a_white_video():
    under = tuple(round(PANEL_TINT * b + (1 - PANEL_TINT) * 255) for b in _rgb(BG))  # the blur of white is white
    assert (_lum(_rgb(TEXT2)) + 0.05) / (_lum(under) + 0.05) >= 4.5


# ---- the overlay frame --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def frame() -> Image.Image:
    return PanelRenderer().render(content())


def strip_alpha(img: Image.Image) -> Image.Image:
    return img.crop((0, FRAME, PW, FRAME + PANEL_MAX_H)).getchannel("A")


def test_the_overlay_is_rgba_of_the_frame_plus_the_mask_strip(frame):
    assert frame.mode == "RGBA" and frame.size == OVERLAY_SIZE == (FRAME, FRAME + PANEL_MAX_H)
    assert len(frame.tobytes()) == FRAME * (FRAME + PANEL_MAX_H) * 4


def test_the_strip_carries_the_panels_rounded_mask_in_its_alpha(frame):
    alpha = strip_alpha(frame)
    assert alpha.getpixel((0, 0)) == 0 and alpha.getpixel((PW // 2, PANEL_MAX_H // 2)) == 255
    assert alpha.tobytes() == rounded_mask((PW, PANEL_MAX_H), PANEL_R).tobytes()
    beyond = frame.crop((PW, FRAME, FRAME, FRAME + PANEL_MAX_H)).getchannel("A")
    assert beyond.getextrema() == (0, 0)


def test_a_shorter_panels_mask_sits_at_its_offset_in_the_strip():
    short = content(hero=None, remaining=None)
    img = PanelRenderer().render(short)
    alpha = strip_alpha(img)
    real_h, _ = layout_panel(short, real_measure)
    assert alpha.crop((0, 0, PW, PANEL_MAX_H - real_h)).getextrema() == (0, 0)
    expected = Image.new("L", (PW, PANEL_MAX_H), 0)
    expected.paste(rounded_mask((PW, real_h), PANEL_R), (0, PANEL_MAX_H - real_h))
    assert alpha.tobytes() == expected.tobytes()
    # and the tint above the panel is clear in the visible frame
    assert img.getpixel((FRAME // 2, FRAME - 40 - real_h - 2))[3] == 0


def test_only_the_top_scrim_clock_and_panel_are_drawn(frame):
    alpha = frame.getchannel("A")
    assert alpha.crop((0, 300, FRAME, PY)).getextrema() == (0, 0)  # the open video between scrim and panel
    assert alpha.crop((0, PY, PX, FRAME)).getextrema() == (0, 0)  # beside the panel
    assert alpha.crop((PX + PW, PY, FRAME, FRAME)).getextrema() == (0, 0)
    assert alpha.crop((0, FRAME - 40, FRAME, FRAME)).getextrema() == (0, 0)  # under it
    assert alpha.getpixel((5, 100)) == round(0.70 * 255)  # the top scrim


def test_the_tint_is_straight_alpha_bg(frame):
    r, g, b, a = frame.getpixel((PX + PW // 2, PY + PAD // 2))  # inside the panel, above the text
    assert (r, g, b) == _rgb(BG) and a == round(PANEL_TINT * 255)
