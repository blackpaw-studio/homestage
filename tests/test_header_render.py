"""The header painter and the HeaderedRenderer decorator."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from PIL import Image, ImageChops

from director.card.header.clock import clock_pose, clock_slot
from director.card.header.paint import HeaderPose, paint_header
from director.card.header.renderer import HeaderedRenderer
from director.card.header.source import ClockHeader
from director.card.header.tokens import FRAME, RESERVE
from director.card.render import RenderResult

TZ = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 7, 2, 14, tzinfo=timezone.utc)  # 9:14 PM in New York
GREY = (40, 40, 48)


def pose(docked: bool = False) -> HeaderPose:
    return HeaderPose(clock_pose(clock_slot(NOW, TZ), docked))


@pytest.mark.parametrize("mode", ["RGB", "RGBA"])
@pytest.mark.parametrize("docked", [False, True])
def test_the_clock_paints_only_inside_the_header_band(mode: str, docked: bool) -> None:
    base = Image.new(mode, (FRAME, FRAME + 300), GREY if mode == "RGB" else (0, 0, 0, 0))
    out = paint_header(base, pose(docked))
    box = ImageChops.difference(out, base).getbbox()
    assert box is not None
    assert 0 <= box[1] and box[3] <= RESERVE


def test_the_idle_clock_is_centred_and_the_docked_clock_sits_at_the_left() -> None:
    base = Image.new("RGB", (FRAME, FRAME), GREY)

    def ink(p: HeaderPose) -> tuple[int, int, int, int]:
        box = paint_header(base, p).convert("L").point(lambda v: 255 if v > 200 else 0).getbbox()
        assert box is not None
        return box

    idle, docked = ink(pose(False)), ink(pose(True))
    assert abs((idle[0] + idle[2]) / 2 - FRAME / 2) < 12  # proportional ink, a glyph's side bearing off centre
    assert 64 <= docked[0] < 64 + 12


def test_no_clock_paints_nothing() -> None:
    base = Image.new("RGB", (FRAME, FRAME), GREY)
    assert paint_header(base, HeaderPose(None)).tobytes() == base.tobytes()


def test_the_header_scales_with_the_frame() -> None:
    small = Image.new("RGB", (544, 544), GREY)
    box = ImageChops.difference(paint_header(small, pose()), small).getbbox()
    assert box is not None and box[3] <= RESERVE / 2


def test_painting_never_changes_its_input() -> None:
    base = Image.new("RGB", (FRAME, FRAME), GREY)
    before = base.tobytes()
    paint_header(base, pose())
    assert base.tobytes() == before


@dataclass
class SpyInner:
    calls: list[tuple[tuple, dict]] = field(default_factory=list)

    def render(self, *args: Any, **kwargs: Any) -> RenderResult:
        self.calls.append((args, kwargs))
        return RenderResult(Image.new("RGB", (FRAME, FRAME), GREY), "content", (), "inner-motion", True)


def headered(inner: SpyInner) -> HeaderedRenderer:
    return HeaderedRenderer(inner, ClockHeader(TZ))


def test_the_inner_frame_comes_back_with_the_clock_on_it() -> None:
    result = headered(SpyInner()).render("card", None, NOW, image=None)
    inner = Image.new("RGB", (FRAME, FRAME), GREY)
    assert ImageChops.difference(result.image, inner).getbbox() is not None
    assert result.content == "content" and result.animating


def test_the_inner_renderer_runs_once_per_render_and_never_for_a_header_repaint() -> None:
    inner = SpyInner()
    renderer = headered(inner)
    first = renderer.render("card", None, NOW, image=None)
    again = renderer.repaint(NOW + timedelta(minutes=1))
    assert again is not None and len(inner.calls) == 1
    assert again.image.tobytes() != first.image.tobytes()  # 9:15


def test_repaint_before_any_render_has_nothing_to_paint_over() -> None:
    assert headered(SpyInner()).repaint(NOW) is None


def test_motion_is_the_inner_motion_paired_with_the_header_motion() -> None:
    inner = SpyInner()
    renderer = headered(inner)
    first = renderer.render("card", None, NOW, image=None, motion=None)
    assert first.motion == ("inner-motion", None)
    renderer.render("card", None, NOW, image=None, motion=first.motion)
    assert inner.calls[1][1]["motion"] == "inner-motion"


def test_a_caller_without_motion_leaves_the_inner_renderer_none() -> None:
    inner = SpyInner()
    headered(inner).render("state", NOW, artwork=None, device="TV")
    assert "motion" not in inner.calls[0][1]


def test_the_time_is_found_among_the_positional_arguments() -> None:
    with pytest.raises(TypeError):
        headered(SpyInner()).render("state", artwork=None)


def test_the_clock_reads_the_injected_now_in_the_directors_zone() -> None:
    source = ClockHeader(TZ)

    def clock_at(now: datetime) -> str:
        pose = source.pose(now, None)
        assert pose.clock is not None
        return pose.clock.text

    assert clock_at(NOW) == "9:14"
    assert clock_at(NOW + timedelta(seconds=59)) == "9:14"
    assert clock_at(NOW + timedelta(seconds=60)) == "9:15"


def test_the_header_layers_are_built_once_per_pose_and_size(monkeypatch: pytest.MonkeyPatch) -> None:
    from director.card.header import paint

    paint._overlay.cache_clear()
    built: list[int] = []
    real = paint._glyph_mask

    def counting(*args: Any) -> Image.Image:
        built.append(1)
        return real(*args)

    monkeypatch.setattr(paint, "_glyph_mask", counting)
    base = Image.new("RGB", (FRAME, FRAME), GREY)
    other = Image.new("RGB", (FRAME, FRAME), (200, 200, 210))
    first = paint_header(base, pose())
    paint_header(other, pose())  # another frame under the same header
    assert len(built) == 1
    paint_header(base, pose(docked=True))  # a new pose
    paint_header(Image.new("RGB", (544, 544), GREY), pose())  # a new size
    assert len(built) == 3
    assert paint_header(base, pose()).tobytes() == first.tobytes()  # and the cached layer paints the same pixels


# ---- the per-source clock toggle ----------------------------------------------------------------------

def test_a_header_with_the_clock_off_has_no_clock_to_paint() -> None:
    assert ClockHeader(TZ, clock=False).pose(NOW, None) == HeaderPose(None)
    assert ClockHeader(TZ).with_clock(False).pose(NOW, None).clock is None
    assert ClockHeader(TZ, clock=False).with_clock(True).pose(NOW, None).clock is not None


def test_a_renderer_with_the_clock_off_leaves_the_frame_as_the_inner_renderer_drew_it() -> None:
    inner = SpyInner()
    off = headered(inner).with_clock(False)
    result = off.render("card", None, NOW, image=None)
    assert result.image.tobytes() == Image.new("RGB", (FRAME, FRAME), GREY).tobytes()
    on = headered(inner).with_clock(True).render("card", None, NOW, image=None)
    assert on.image.tobytes() != result.image.tobytes()


def test_with_clock_makes_an_independent_renderer_over_the_same_inner_one() -> None:
    inner = SpyInner()
    original = headered(inner)
    original.render("card", None, NOW, image=None)
    other = original.with_clock(False)
    assert other.repaint(NOW) is None  # no inner frame of its own yet: it never borrows the original's
    other.render("card", None, NOW, image=None)
    assert len(inner.calls) == 2
