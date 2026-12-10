"""Rule rotation in the evaluator: cursor, selection and wake edges. Pure; the cursor is stepped the way the runner does."""

from dataclasses import replace
from datetime import timedelta

import pytest

from director.config import RetryConfig
from director.evaluator import (
    Desired,
    Inputs,
    Manual,
    Suppression,
    desired,
    next_wake,
    rotation_cursor,
)
from director.rules import Rule, StreamSource
from director.settings import EffectiveSettings
from tests.fakes import FakeSun
from tests.test_evaluator import FRI, SUN, TZ, at

SOURCES = tuple(StreamSource(id=s, name=s.title(), url=f"https://n/{s}") for s in ("x", "y", "z"))
DAILY = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def mk(id, start="10:00", end="12:00", source_id="x", mode="rotate", enabled=True, **trigger) -> Rule:
    return Rule.model_validate({
        "id": id, "name": id.title(), "enabled": enabled, "source_id": source_id, "mode": mode,
        "trigger": {"type": "schedule", "days": list(DAILY), "start": start, "end": end, **trigger},
        "active_hours": None})


def inputs(*rules, interval=5, interval_s=None, **kw) -> Inputs:
    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=SOURCES, rules=tuple(rules),
                                 rotate_interval_s=interval * 60 if interval_s is None else interval_s)
    return Inputs(settings=settings, sun=SUN, tz=TZ, **kw)


def t(hh, mm=0, ss=0):
    return at(FRI, hh, mm, ss)


def step(i: Inputs, now) -> tuple[Inputs, Desired | None]:
    """One runner evaluation: advance the cursor, then evaluate with it stored."""
    i = replace(i, rotation=rotation_cursor(now, i))
    return i, desired(now, i)


def run(i: Inputs, *times) -> tuple[Inputs, list[str | None]]:
    picks = []
    for now in times:
        i, d = step(i, now)
        picks.append(None if d is None else d.rule_id)
    return i, picks


# ---- take-over vs rotate ----------------------------------------------------------------------


@pytest.mark.parametrize("order", ["above", "between", "below"])
def test_a_takeover_rule_beats_rotate_rules_wherever_it_sits(order):
    a, b, tk = mk("a"), mk("b"), mk("tk", mode="takeover")
    rules = {"above": (tk, a, b), "between": (a, tk, b), "below": (a, b, tk)}[order]
    _, picks = run(inputs(*rules), t(10, 0), t(10, 7), t(10, 12))
    assert picks == ["tk", "tk", "tk"]


def test_a_single_rotate_rule_plays_plainly():
    d = desired(t(10, 30), inputs(mk("a")))
    assert d == Desired("a", "x", t(10), t(12))
    assert d.slot_start is None and d.rotation is None
    assert d.key == ("a", t(10), "x")


# ---- cycling ----------------------------------------------------------------------------------


def test_three_rules_cycle_in_list_order_and_wrap():
    i = inputs(mk("a"), mk("b", source_id="y"), mk("c", source_id="z"))
    _, picks = run(i, t(10, 0), t(10, 4, 59), t(10, 5), t(10, 10), t(10, 15), t(10, 20))
    assert picks == ["a", "a", "b", "c", "a", "b"]


def test_a_slot_carries_its_position_and_ends_at_the_slot_end():
    i = inputs(mk("a"), mk("b", source_id="y"), mk("c", source_id="z"))
    i, d = step(i, t(10, 0))
    assert d.slot_start == t(10) and d.until == t(10, 5)
    assert (d.rotation.index, d.rotation.count, d.rotation.next_rule_id, d.rotation.slot_end) == (
        1, 3, "b", t(10, 5))
    i, _ = step(i, t(10, 5))
    _, d = step(i, t(10, 10))  # c's slot
    assert (d.rotation.index, d.rotation.next_rule_id) == (3, "a")


def test_slots_turn_over_every_15_seconds_at_the_floor():
    i = inputs(mk("a"), mk("b", source_id="y"), interval_s=15)
    i, picks = run(i, t(10, 0, 0), t(10, 0, 14), t(10, 0, 15), t(10, 0, 29), t(10, 0, 30))
    assert picks == ["a", "a", "b", "b", "a"]
    assert i.rotation.slot_start == t(10, 0, 30)
    assert next_wake(t(10, 0, 30), i) == t(10, 0, 45)


def test_a_short_stored_interval_is_held_to_a_minute_when_seamless_is_off():
    i = inputs(mk("a"), mk("b", source_id="y"), interval_s=15, seamless_switch=False)
    i, picks = run(i, t(10, 0, 0), t(10, 0, 15), t(10, 0, 59), t(10, 1, 0))
    assert picks == ["a", "a", "a", "b"]


def test_each_slot_has_its_own_key_even_for_the_same_rule():
    i = inputs(mk("a"), mk("b"))
    i, first = step(i, t(10, 0))
    i, _ = step(i, t(10, 5))
    _, third = step(i, t(10, 10))
    assert third.rule_id == "a" and third.key != first.key and third.start == first.start


def test_the_slot_end_is_capped_by_the_rules_own_window():
    i = inputs(mk("a", "10:00", "10:03"), mk("b", source_id="y"))
    _, d = step(i, t(10, 1))
    assert d.rule_id == "a" and d.until == t(10, 3)


# ---- membership changes -----------------------------------------------------------------------


def test_a_rule_whose_trigger_ends_mid_slot_hands_over_at_once_with_a_fresh_slot():
    i = inputs(mk("a"), mk("b", "10:00", "10:02", source_id="y"), mk("c", source_id="z"))
    i, picks = run(i, t(10, 0), t(10, 5))  # a, then b's slot (b's window ends 10:02, long before)
    assert picks == ["a", "c"]
    i, d = step(i, t(10, 7))
    assert d.rule_id == "c" and d.slot_start == t(10, 5)


def test_a_rule_dropping_out_mid_slot_gives_the_next_rule_a_slot_starting_now():
    i = inputs(mk("a", "10:00", "10:03"), mk("b", source_id="y"), mk("c", source_id="z"))
    i, picks = run(i, t(10, 0), t(10, 3))
    assert picks == ["a", "b"]
    _, d = step(i, t(10, 3))
    assert d.slot_start == t(10, 3)


def test_a_newly_eligible_rule_waits_for_the_slot_to_end_then_plays_in_its_list_position():
    i = inputs(mk("a"), mk("b", source_id="y"), mk("c", "10:02", "12:00", source_id="z"))
    i, picks = run(i, t(10, 0), t(10, 3))
    assert picks == ["a", "a"]  # c became eligible at 10:02 but never cuts in
    i, picks = run(i, t(10, 5), t(10, 10), t(10, 15))
    assert picks == ["b", "c", "a"]


def test_a_cap_expiring_while_the_rule_waits_gets_it_skipped():
    i = inputs(mk("a"), mk("b", "10:00", "10:03", source_id="y"), mk("c", source_id="z"))
    _, picks = run(i, t(10, 0), t(10, 3), t(10, 5), t(10, 10))  # b's window closes before its turn
    assert picks == ["a", "a", "c", "a"]


def test_a_suppressed_rule_is_skipped():
    sup = Suppression("b", t(10), t(12))
    i = inputs(mk("a"), mk("b", source_id="y"), mk("c", source_id="z"), suppressions=(sup,))
    _, picks = run(i, t(10, 0), t(10, 5), t(10, 10))
    assert picks == ["a", "c", "a"]


def test_dismissing_the_playing_rule_moves_on_at_once():
    i = inputs(mk("a"), mk("b", source_id="y"), mk("c", source_id="z"))
    i, d = step(i, t(10, 0))
    i = replace(i, suppressions=(Suppression("a", d.start, t(12)),))
    _, d = step(i, t(10, 1))
    assert d.rule_id == "b" and d.slot_start == t(10, 1)


def test_a_deleted_cursor_rule_hands_over_from_the_top_of_the_list_with_a_fresh_slot():
    a, b, c = mk("a"), mk("b", source_id="y"), mk("c", source_id="z")
    i, d = step(inputs(a, b, c), t(10, 0))
    i, d = step(i, t(10, 5))
    assert d.rule_id == "b"
    i = replace(i, settings=replace(i.settings, rules=(a, c)))  # b deleted mid-slot
    _, d = step(i, t(10, 6))
    assert d.rule_id == "a" and d.slot_start == t(10, 6)


def test_a_cursor_rule_switched_to_takeover_leaves_rotation_for_the_takeover():
    a, b = mk("a"), mk("b", source_id="y")
    i, _ = step(inputs(a, b), t(10, 0))
    a_takeover = a.model_copy(update={"mode": "takeover"})
    i = replace(i, settings=replace(i.settings, rules=(a_takeover, b)))
    _, d = step(i, t(10, 1))
    assert d.rule_id == "a" and d.rotation is None


# ---- take-over and manual interruptions -------------------------------------------------------


def test_after_a_takeover_rotation_resumes_with_the_rule_after_the_one_last_shown():
    a, b, c = mk("a"), mk("b", source_id="y"), mk("c", source_id="z")
    tk = mk("tk", "10:06", "10:20", mode="takeover")
    i = inputs(a, b, c, tk)
    i, picks = run(i, t(10, 0), t(10, 5), t(10, 6), t(10, 20))
    assert picks == ["a", "b", "tk", "c"]  # b was last shown, so c next, not a


def test_a_takeover_that_ends_while_a_was_showing_resumes_with_b_not_a():
    a, b = mk("a"), mk("b", source_id="y")
    tk = mk("tk", "10:01", "10:03", mode="takeover")
    _, picks = run(inputs(a, b, tk), t(10, 0), t(10, 2), t(10, 3))
    assert picks == ["a", "tk", "b"]


def test_manual_pre_empts_and_the_next_rule_plays_when_it_expires():
    a, b = mk("a"), mk("b", source_id="y")
    i = inputs(a, b)
    i, _ = step(i, t(10, 0))  # a
    i = replace(i, manual=Manual("z", t(10, 1), t(10, 4)))
    i, d = step(i, t(10, 2))
    assert d.rule_id == "manual"
    i, d = step(i, t(10, 4))
    assert d.rule_id == "b"


def test_rules_blocked_by_skip_pauses_rotation_and_resumes_after_the_last_shown():
    i = inputs(mk("a"), mk("b", source_id="y"))
    i, _ = step(i, t(10, 0))
    blocked = replace(i, skip_until=t(10, 9))
    blocked, d = step(blocked, t(10, 6))
    assert d is None
    _, d = step(replace(blocked, skip_until=None), t(10, 9))
    assert d.rule_id == "b"


# ---- growth and shrinkage ---------------------------------------------------------------------


def test_growing_from_one_rule_to_two_gives_the_incumbent_a_fresh_slot_and_the_newcomer_waits():
    a, b = mk("a"), mk("b", "10:20", "12:00", source_id="y")
    i, d = step(inputs(a, b), t(10, 0))
    assert d.slot_start is None and d.rotation is None  # alone: plain
    i, d = step(i, t(10, 20))  # b appears
    assert d.rule_id == "a" and d.slot_start == t(10, 20) and d.rotation.index == 1
    assert d.rotation.next_rule_id == "b" and d.rotation.count == 2
    _, d = step(i, t(10, 25))
    assert d.rule_id == "b"


def test_shrinking_to_one_rule_ends_rotation_and_it_plays_plainly():
    i = inputs(mk("a"), mk("b", "10:00", "10:08", source_id="y"))
    i, picks = run(i, t(10, 0), t(10, 5))
    assert picks == ["a", "b"]
    _, d = step(i, t(10, 8))
    assert d.rule_id == "a" and d.slot_start is None and d.rotation is None


# ---- next_wake and the cursor invariant -------------------------------------------------------


def test_next_wake_is_the_slot_end():
    i, d = step(inputs(mk("a"), mk("b", source_id="y")), t(10, 0))
    assert next_wake(t(10, 0), i) == t(10, 5)
    assert next_wake(t(10, 3), i) == t(10, 5)


def test_a_slot_that_would_outlast_a_rules_window_wakes_at_the_earlier_edge():
    i, _ = step(inputs(mk("a", "10:00", "10:03"), mk("b", source_id="y")), t(10, 0))
    assert next_wake(t(10, 0), i) == t(10, 3)


def test_a_late_wake_starts_the_new_slot_now_and_moves_on_one_rule():
    i = inputs(mk("a"), mk("b", source_id="y"), mk("c", source_id="z"))
    i, _ = step(i, t(10, 0))
    i, d = step(i, t(10, 17))  # stalled for 17 minutes
    assert d.rule_id == "b" and d.slot_start == t(10, 17)


def test_a_restart_begins_at_the_top_of_the_list():
    _, d = step(inputs(mk("a"), mk("b", source_id="y")), t(10, 33))
    assert d.rule_id == "a" and d.slot_start == t(10, 33)


def test_without_rotate_rules_nothing_changes_and_the_cursor_stays_empty():
    i = inputs(mk("a", mode="takeover"), mk("b", mode="takeover", source_id="y"))
    assert rotation_cursor(t(10, 30), i) is None
    d = desired(t(10, 30), i)
    assert d == Desired("a", "x", t(10), t(12))


SCENARIOS = {
    "fresh": (lambda: inputs(mk("a"), mk("b", source_id="y"), mk("c", source_id="z")), (t(10, 0), t(10, 5), t(10, 9))),
    "solo": (lambda: inputs(mk("a")), (t(10, 0), t(10, 30))),
    "takeover": (lambda: inputs(mk("a"), mk("b", source_id="y"), mk("tk", "10:03", "10:20", mode="takeover")),
                 (t(10, 0), t(10, 3), t(10, 20), t(10, 26))),
    "growth": (lambda: inputs(mk("a"), mk("b", "10:20", "12:00", source_id="y")), (t(10, 0), t(10, 20), t(10, 26))),
    "none": (lambda: inputs(), (t(10, 0),)),
}


@pytest.mark.parametrize("name", SCENARIOS)
def test_the_cursor_is_idempotent_at_the_same_instant(name):
    make, times = SCENARIOS[name]
    i = make()
    for now in times:
        i = replace(i, rotation=rotation_cursor(now, i))
        once = rotation_cursor(now, i)
        assert rotation_cursor(now, replace(i, rotation=once)) == once
        assert desired(now, i) == desired(now, replace(i, rotation=once))


# ---- dismissing the whole rotation ------------------------------------------------------------


def test_rotation_suppressions_cover_every_eligible_rotate_rule_with_its_own_span():
    from director.evaluator import rotation_suppressions

    i = inputs(mk("a"), mk("b", "10:00", "11:00", source_id="y"), mk("c", "10:30", "12:00", source_id="z"))
    i, d = step(i, t(10, 5))  # c is not eligible yet
    got = rotation_suppressions(d, i, t(10, 5))
    assert got == (Suppression("a", t(10), t(12)), Suppression("b", t(10), t(11)))


def test_rotation_suppressions_always_include_the_dismissed_rule():
    from director.evaluator import rotation_suppressions

    i = inputs(mk("a"), mk("b", source_id="y"))
    i, d = step(i, t(10, 0))
    blocked = replace(i, skip_until=t(10, 30))  # nothing eligible, but the shown rule is still dismissed
    assert rotation_suppressions(d, blocked, t(10, 1)) == (Suppression("a", t(10), t(12)),)
