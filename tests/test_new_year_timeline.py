"""Which moment of the New Year show a frame is for: the clock as it will be seen, and the entity's say."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from director.card.event.new_year.timeline import FIREWORKS_S, HOLD_S, State, step, year_for

TZ = ZoneInfo("America/Chicago")
MIDNIGHT = datetime(2027, 1, 1, 0, 0, tzinfo=TZ).astimezone(timezone.utc)
TICK = 1 / 15
DELAY = 5.0
ON, OFF = "on", "off"


class Run:
    """Looks at the timeline as the feed does. `at` is real time in seconds from midnight; what is seen is `delay`
    later."""

    def __init__(self, delay: float = DELAY, tz: ZoneInfo = TZ) -> None:
        self.delay, self.tz = delay, tz
        self.show: State = None
        self.t: float | None = None
        self.until = math.inf

    def look(self, at: float, entity: str | None = None) -> float:
        self.show, self.t, self.until = step(self.show, MIDNIGHT + timedelta(seconds=at), self.delay, self.tz,
                                             entity, self.t)
        return self.t

    def play(self, start: float, stop: float, entity: str | None = None) -> list[float]:
        """A look every tick from `start` to `stop`."""
        return [self.look(start + i * TICK, entity) for i in range(round((stop - start) / TICK))]


def even(times: list[float]) -> bool:
    """Every look moves the show on by about a frame: no jump, no stall, no restart."""
    return all(0 < b - a < 2 * TICK for a, b in zip(times, times[1:]))


def test_the_clock_counts_down_to_the_midnight_that_will_be_seen() -> None:
    assert Run().look(-60) == pytest.approx(-55)
    assert Run(delay=0).look(-60) == pytest.approx(-60)


def test_by_clock_the_fireworks_last_a_minute_then_calm() -> None:
    run = Run()
    times = run.play(-8, 70)
    assert even(times)
    assert run.until == FIREWORKS_S == 60
    assert times[-1] > 60  # calm: nothing more is fired


@pytest.mark.parametrize("entity", [None, "unavailable", "unknown", "", "cleaning", OFF])
def test_without_a_say_from_the_entity_the_clock_decides(entity: str | None) -> None:
    run = Run()
    assert run.look(-30, entity) == pytest.approx(-25)
    assert run.look(10, entity) == pytest.approx(15) and run.until == 60


@pytest.mark.parametrize("skew", [-6.0, -3.0, 0.0, 0.5, 8.0])
def test_the_entity_turning_on_around_midnight_neither_restarts_nor_jumps_the_show(skew: float) -> None:
    run = Run()
    times = run.play(-20, skew) + run.play(skew, 25, ON)
    assert even(times)
    assert run.until == math.inf
    assert times[-1] == pytest.approx(30, abs=2 * TICK)


def test_the_entity_turning_on_early_with_no_delay_keeps_the_countdown() -> None:
    run = Run(delay=0)
    times = run.play(-20, -3) + run.play(-3, 5, ON)
    assert even(times) and times[0] == pytest.approx(-20)


def test_with_the_entity_on_the_show_runs_past_the_minute_until_it_goes_off() -> None:
    run = Run()
    times = run.play(-10, 0) + run.play(0, 180, ON)
    assert even(times) and run.until == math.inf
    run.look(180, OFF)
    assert run.until == pytest.approx(185, abs=2 * TICK)
    stopped = run.until
    run.play(180 + TICK, 200, OFF)
    assert run.until == stopped and run.t > stopped + 10  # calm


def test_off_within_the_first_minute_is_calm_and_the_clock_does_not_revive_it() -> None:
    run = Run()
    run.play(0, 20, ON)
    run.play(20, 40, OFF)
    assert run.until == pytest.approx(25, abs=2 * TICK)


@pytest.mark.parametrize("doubt", [None, "unavailable", "unknown"])
def test_losing_the_entity_mid_show_does_not_stop_it(doubt: str | None) -> None:
    run = Run()
    times = run.play(0, 70, ON) + run.play(70, 100, doubt) + run.play(100, 130, ON)
    assert even(times) and run.until == math.inf


def test_an_entity_lost_for_good_ends_the_show_by_letting_the_shells_burn_out() -> None:
    run = Run()
    run.play(0, 10, ON)
    lost = 10 + HOLD_S + 1
    run.look(lost)
    assert run.until == pytest.approx(lost + DELAY, abs=TICK)  # nothing new is fired; what is in the air stays
    run.look(lost + 2)
    assert run.until == pytest.approx(lost + DELAY, abs=TICK)
    run.look(lost + 3, ON)
    assert run.until == math.inf  # heard again: the show resumes where the clock is
    assert run.t == pytest.approx(lost + 3 + DELAY, abs=TICK)


def test_an_entity_lost_within_the_first_minute_still_leaves_the_clock_its_minute() -> None:
    run = Run()
    run.look(-10, ON)
    run.show = replace(run.show, heard=run.show.heard - timedelta(seconds=HOLD_S))
    run.look(5)
    assert run.until == FIREWORKS_S


def test_a_preview_left_without_word_goes_back_to_the_countdown() -> None:
    run = Run()
    run.look(-3600, ON)
    assert run.look(-3600 + HOLD_S + 1) == pytest.approx(-3600 + HOLD_S + 1 + DELAY, abs=TICK)


def test_the_entity_turned_on_early_previews_from_the_start() -> None:
    run = Run()
    assert run.look(-3600 * 9) < 0
    assert run.look(-3600 * 8, ON) == 0 and run.until == math.inf
    assert run.look(-3600 * 8 + 0.5, ON) == pytest.approx(0.5, abs=TICK)
    assert run.look(-3600 * 8 + 90, ON) == pytest.approx(90) and run.until == math.inf


def test_a_preview_left_on_runs_through_midnight_without_restarting() -> None:
    run = Run()
    assert even(run.play(-40, 20, ON))
    assert run.t == pytest.approx(60, abs=2 * TICK) and run.until == math.inf


def test_a_preview_stopped_early_is_calm_until_the_real_midnight_which_still_comes() -> None:
    run = Run()
    run.play(-600, -590, ON)
    run.look(-590, OFF)
    assert run.until == pytest.approx(10, abs=2 * TICK)
    assert run.look(-300, OFF) == pytest.approx(300) and run.until < 11  # still calm, not counting down
    assert run.look(-4, OFF) == pytest.approx(1) and run.until == FIREWORKS_S
    assert run.look(20, OFF) == pytest.approx(25) and run.until == FIREWORKS_S


def test_a_preview_stopped_before_midnight_does_not_stop_the_real_show() -> None:
    run = Run()
    run.play(-600, -590, ON)
    run.look(-590, OFF)
    times = run.play(-20, 0, OFF) + run.play(0, 90, ON)
    assert even(times[25 * 15:]) and run.until == math.inf
    assert run.t == pytest.approx(95, abs=2 * TICK)


def test_off_again_just_before_midnight_leaves_the_countdown_alone() -> None:
    run = Run()
    times = run.play(-12, -7, ON) + run.play(-7, -5.5, OFF)
    assert even(times) and times[-1] < 0 and run.until == FIREWORKS_S


def test_a_feed_that_starts_mid_show_joins_it_where_the_clock_is() -> None:
    assert Run().look(120, ON) == pytest.approx(125)


@pytest.mark.parametrize(("seen", "year"), [
    (datetime(2026, 12, 1), 2027), (datetime(2026, 12, 31, 23, 59, 59), 2027), (datetime(2027, 1, 1), 2027),
    (datetime(2027, 1, 31), 2027), (datetime(2027, 2, 1), 2028), (datetime(2026, 7, 4), 2027),
])
def test_the_year_is_the_coming_one_and_in_january_the_current_one(seen: datetime, year: int) -> None:
    assert year_for(seen) == year


def test_midnight_is_the_homes_midnight() -> None:
    east = Run(tz=ZoneInfo("America/New_York"))
    assert east.look(-3600 - 30) == pytest.approx(-25)


def test_a_change_of_time_zone_is_followed_at_once() -> None:
    run = Run()
    run.look(-30)
    run.tz = ZoneInfo("America/New_York")
    assert run.look(-30 + TICK) == pytest.approx(3600 - 25, abs=TICK)


def test_a_change_of_delay_is_followed() -> None:
    run = Run()
    run.play(-30, -29)
    run.delay = 12.0
    assert run.look(-29) == pytest.approx(-17, abs=TICK)
    run.delay = 11.5  # a small step back is waited out, never played backwards
    later = run.play(-29 + TICK, -27)
    assert all(b >= a for a, b in zip(later, later[1:]))
    assert later[-1] == pytest.approx(-27 - TICK + 11.5, abs=2 * TICK)


def test_a_clock_that_steps_is_followed_both_ways() -> None:
    run = Run()
    run.look(-100)
    assert run.look(-40) == pytest.approx(-35)
    assert run.look(-200) == pytest.approx(-195)


def test_a_clock_stepping_back_during_a_preview_starts_it_over() -> None:
    run = Run()
    run.look(-9000, ON)
    run.look(-8990, ON)
    assert run.look(-9500, ON) == 0


def test_looks_that_jitter_move_the_show_in_whole_frames() -> None:
    run = Run()
    times = [run.look(-30 + i * TICK + (0.4 * TICK if i % 2 else -0.4 * TICK)) for i in range(60)]
    assert even(times)
    assert all(abs(b - a - TICK) < 1e-6 for a, b in zip(times, times[1:]))
