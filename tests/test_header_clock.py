"""The header clock's slot and pose."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from director.card.fonts import SEMIBOLD
from director.card.header.clock import clock_glyphs, clock_pose, clock_slot
from director.card.header.tokens import CLOCK_BASE, CLOCK_PX, FRAME, MARGIN
from director.card.header.type import measure

TZ = ZoneInfo("America/New_York")


def at(hour: int, minute: int = 14) -> datetime:
    return datetime(2026, 12, 7, hour + 5, minute, tzinfo=timezone.utc)  # New York is UTC-5 in December


def test_the_slot_carries_the_time_as_shown() -> None:
    assert clock_slot(at(9), TZ).text == "9:14"
    assert clock_slot(at(12, 41), TZ).text == "12:41"


def test_a_two_digit_hour_widens_the_slot() -> None:
    assert clock_slot(at(10), TZ).width > clock_slot(at(9), TZ).width


def test_the_slot_does_not_change_with_the_minutes() -> None:
    assert clock_slot(at(9, 11), TZ).width == clock_slot(at(9, 58), TZ).width


def test_the_slot_always_fits_the_clock_it_holds() -> None:
    for hour, minute in ((9, 14), (10, 0), (11, 11), (12, 41), (1, 8)):
        slot = clock_slot(at(hour, minute), TZ)
        assert slot.width >= measure(slot.text, CLOCK_PX, SEMIBOLD)


def test_idle_centres_on_the_frame() -> None:
    pose = clock_pose(clock_slot(at(9), TZ), docked=False)
    assert (pose.x, pose.anchor) == (FRAME / 2, "m")


def test_docked_starts_at_the_margin() -> None:
    pose = clock_pose(clock_slot(at(9), TZ), docked=True)
    assert (pose.x, pose.anchor) == (MARGIN, "l")


def test_the_pose_is_110_px_semibold_on_baseline_140() -> None:
    for docked in (False, True):
        pose = clock_pose(clock_slot(at(9), TZ), docked=docked)
        assert (pose.base, pose.px, pose.weight) == (CLOCK_BASE, CLOCK_PX, SEMIBOLD) == (140, 110, 600)


def test_the_glyphs_spell_the_time_with_proportional_digits() -> None:
    def run(hour: int, minute: int):
        return clock_glyphs(clock_pose(clock_slot(at(hour, minute), TZ), docked=True))

    assert "".join(g.char for g in run(9, 14)) == "9:14"
    assert run(11, 11)[-1].x < run(10, 0)[-1].x  # no cell padding: "11:11" is narrower than "10:00"
