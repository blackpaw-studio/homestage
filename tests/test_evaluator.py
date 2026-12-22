"""Evaluator: which (rule, source) should play now, and when that can next change. Pure; fake sun."""

from dataclasses import replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from director.activities.model import AGENDA_TODAY
from director.config import RetryConfig
from director.evaluator import (
    MANUAL,
    Desired,
    Inputs,
    Manual,
    Outlook,
    PopUp,
    Suppression,
    Track,
    advance_ha,
    advance_held,
    desired,
    held_matches,
    next_fire,
    next_local_midnight,
    next_wake,
    record_fire,
    rule_outlook,
    suppression_for,
    trigger_window,
)
from director.ha import EntityData
from director.rules import Rule, StreamSource
from director.settings import EffectiveSettings
from tests.fakes import FakeSun

TZ = ZoneInfo("America/New_York")
FRI = date(2026, 12, 4)
SAT = FRI + timedelta(days=1)
NOISE = "binary_sensor.noise"


def at(day: date, hh: int, mm: int = 0, ss: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm, ss), tzinfo=TZ)


SUN = FakeSun(TZ)
SOURCES = (StreamSource(id="harbor", name="Harbor", url="https://n/x"), StreamSource(id="sky", name="Sky", url="rtsp://s/x"))


def mk(id, trigger, source_id="harbor", enabled=True, active_hours=None) -> Rule:
    return Rule.model_validate({"id": id, "name": id.title(), "enabled": enabled, "source_id": source_id,
                                "trigger": trigger, "active_hours": active_hours})


def sunset(start=-45, end=15):
    return {"type": "sun", "event": "sunset", "start_offset_min": start, "end_offset_min": end}


def schedule(start, end, days=("mon", "tue", "wed", "thu", "fri", "sat", "sun")):
    return {"type": "schedule", "days": list(days), "start": start, "end": end}


def ha(hold=5, max_min=None, match=None):
    return {"type": "ha_state", "entity_id": NOISE, "match": match or {"equals": "on"},
            "hold_after_min": hold, "max_min": max_min}


GOLDEN = mk("golden", sunset())


def inputs(*rules, enabled=True, sources=SOURCES, **kw) -> Inputs:
    settings = EffectiveSettings(enabled=enabled, retry=RetryConfig(), sources=sources, rules=tuple(rules))
    return Inputs(settings=settings, sun=SUN, tz=TZ, **kw)


def pick(i: Inputs, now: datetime) -> tuple[str, str] | None:
    d = desired(now, i)
    return None if d is None else (d.rule_id, d.source_id)


# ---- windows --------------------------------------------------------------------------------------


def test_sunset_window_is_the_instant_plus_offsets():
    w = trigger_window(GOLDEN.trigger, FRI, SUN, TZ)
    assert (w.start, w.end) == (at(FRI, 18, 15), at(FRI, 19, 15))


def test_golden_hour_offsets_shift_each_edge():
    trigger = mk("g", {"type": "sun", "event": "golden_hour_morning", "start_offset_min": -10,
                       "end_offset_min": 20}).trigger
    w = trigger_window(trigger, FRI, SUN, TZ)
    assert (w.start, w.end) == (at(FRI, 6, 20), at(FRI, 7, 50))


def test_a_golden_hour_window_that_comes_out_empty_never_matches():
    rule = mk("g", {"type": "sun", "event": "golden_hour_evening", "start_offset_min": 40,
                    "end_offset_min": -30})
    assert trigger_window(rule.trigger, FRI, SUN, TZ) is None
    assert all(desired(at(FRI, h, m), inputs(rule)) is None for h in range(17, 21) for m in (0, 30))


def test_rule_matches_inside_its_window_only():
    i = inputs(GOLDEN)
    assert pick(i, at(FRI, 18, 14, 59)) is None
    assert desired(at(FRI, 18, 15), i) == Desired("golden", "harbor", at(FRI, 18, 15), at(FRI, 19, 15))
    assert pick(i, at(FRI, 19, 15)) is None


def test_schedule_crossing_midnight_matches_after_midnight_on_the_next_day():
    i = inputs(mk("late", schedule("22:00", "02:00", days=["fri"])))
    assert desired(at(SAT, 1), i).start == at(FRI, 22)
    assert desired(at(SAT, 1), i).until == at(SAT, 2)
    assert pick(i, at(SAT, 2)) is None


def test_schedule_days_follow_the_day_the_window_starts():
    i = inputs(mk("late", schedule("22:00", "02:00", days=["fri"])))
    assert pick(i, at(FRI, 1)) is None  # Thursday night's window: thu isn't listed
    assert pick(i, at(SAT, 23)) is None  # Saturday's window: sat isn't listed
    assert pick(i, at(FRI, 22, 30)) == ("late", "harbor")


# ---- order, preemption, resume --------------------------------------------------------------------


def test_a_higher_rule_preempts_and_the_lower_one_resumes_with_its_original_start():
    i = inputs(mk("sched", schedule("18:30", "19:00"), source_id="sky"), GOLDEN)
    assert desired(at(FRI, 18, 20), i).key == ("golden", at(FRI, 18, 15), "harbor")
    assert pick(i, at(FRI, 18, 30)) == ("sched", "sky")
    resumed = desired(at(FRI, 19, 0), i)
    assert resumed.key == ("golden", at(FRI, 18, 15), "harbor")


def test_disabled_rule_is_skipped():
    i = inputs(mk("sched", schedule("18:00", "20:00"), enabled=False, source_id="sky"), GOLDEN)
    assert pick(i, at(FRI, 18, 30)) == ("golden", "harbor")


def test_a_rule_whose_source_is_missing_is_skipped_and_the_next_rule_wins():
    i = inputs(mk("sched", schedule("18:00", "20:00"), source_id="gone"), GOLDEN)
    assert pick(i, at(FRI, 18, 30)) == ("golden", "harbor")


def test_global_disable_leaves_only_manual_play():
    manual = Manual("sky", at(FRI, 18, 20), at(FRI, 19, 20))
    assert desired(at(FRI, 18, 30), inputs(GOLDEN, enabled=False)) is None
    d = desired(at(FRI, 18, 30), inputs(GOLDEN, enabled=False, manual=manual))
    assert d == Desired(MANUAL, "sky", at(FRI, 18, 20), at(FRI, 19, 20))


def test_manual_play_ranks_above_every_rule_and_ends_at_its_until():
    i = inputs(GOLDEN, manual=Manual("sky", at(FRI, 18, 0), at(FRI, 18, 40)))
    assert pick(i, at(FRI, 18, 30)) == (MANUAL, "sky")
    assert pick(i, at(FRI, 18, 40)) == ("golden", "harbor")


# ---- active hours ---------------------------------------------------------------------------------


def test_active_hours_gate_matching_and_clip_until():
    rule = mk("night", schedule("18:00", "08:00"), active_hours={"start": "19:00", "end": "07:00"})
    i = inputs(rule)
    assert pick(i, at(FRI, 18, 30)) is None
    d = desired(at(FRI, 20), i)
    assert d.start == at(FRI, 18) and d.until == at(SAT, 7)
    assert pick(i, at(SAT, 7, 30)) is None


def test_active_hours_inside_the_day():
    rule = mk("day", schedule("06:00", "23:00"), active_hours={"start": "09:00", "end": "17:00"})
    i = inputs(rule)
    assert pick(i, at(FRI, 8, 59)) is None
    assert desired(at(FRI, 9), i).until == at(FRI, 17)


# ---- Home Assistant -------------------------------------------------------------------------------


def feed(rules, steps, history=None):
    """Run advance_ha over [(now, state | None, connected)] and return the final history."""
    history = {} if history is None else history
    for now, value, connected in steps:
        states = {} if value is None else {NOISE: value}
        history = advance_ha(history, rules, states, connected, now)
    return history


def test_ha_rule_holds_after_the_entity_clears_and_rematching_keeps_the_start():
    rule = mk("noise", ha(hold=5), source_id="sky")
    t0, clear = at(FRI, 20), at(FRI, 20, 10)
    history = feed([rule], [(t0, "on", True), (clear, "off", True)])
    i = inputs(rule, ha_history=history)
    held = desired(clear + timedelta(minutes=4, seconds=59), i)
    assert held.start == t0 and held.until == clear + timedelta(minutes=5)
    assert desired(clear + timedelta(minutes=5), i) is None
    again = feed([rule], [(clear + timedelta(minutes=3), "on", True)], history)
    assert desired(clear + timedelta(minutes=3), inputs(rule, ha_history=again)).start == t0


def test_ha_rule_while_matching_without_a_cap_has_an_open_until():
    rule = mk("noise", ha())
    history = feed([rule], [(at(FRI, 20), "on", True)])
    assert desired(at(FRI, 23), inputs(rule, ha_history=history)).until is None


def test_ha_hold_of_zero_ends_as_soon_as_the_entity_clears():
    rule = mk("noise", ha(hold=0))
    history = feed([rule], [(at(FRI, 20), "on", True), (at(FRI, 20, 5), "off", True)])
    assert desired(at(FRI, 20, 5), inputs(rule, ha_history=history)) is None


def test_after_the_cap_the_rule_waits_for_a_clear_before_it_can_activate_again():
    rule = mk("noise", ha(hold=5, max_min=30))
    t0 = at(FRI, 20)
    history = feed([rule], [(t0, "on", True)])
    assert desired(t0 + timedelta(minutes=29), inputs(rule, ha_history=history)).until == t0 + timedelta(minutes=30)
    history = feed([rule], [(t0 + timedelta(minutes=30), "on", True), (t0 + timedelta(hours=2), "on", True)], history)
    assert desired(t0 + timedelta(hours=2), inputs(rule, ha_history=history)) is None
    history = feed([rule], [(t0 + timedelta(hours=3), "off", True), (t0 + timedelta(hours=3, minutes=1), "on", True)],
                   history)
    d = desired(t0 + timedelta(hours=3, minutes=1), inputs(rule, ha_history=history))
    assert d.start == t0 + timedelta(hours=3, minutes=1)


def test_a_disconnected_client_still_matches_the_directors_own_agenda_entity():
    agenda = mk("agenda", {"type": "ha_state", "entity_id": AGENDA_TODAY, "match": {"above": 0},
                           "hold_after_min": 0, "max_min": None})
    matches = held_matches({AGENDA_TODAY: "2", NOISE: "on"}, False, {})
    assert matches(agenda.trigger)
    assert not matches(mk("noise", ha()).trigger)
    assert not held_matches({AGENDA_TODAY: "0"}, False, {})(agenda.trigger)
    assert not held_matches({}, False, {})(agenda.trigger)  # nothing fetched yet


def test_a_disconnected_client_counts_as_not_matching():
    rule = mk("noise", ha(hold=5))
    t0 = at(FRI, 20)
    history = feed([rule], [(t0, "on", True), (t0 + timedelta(minutes=1), "on", False)])
    assert history[rule.trigger].cleared_at == t0 + timedelta(minutes=1)
    assert desired(t0 + timedelta(minutes=6), inputs(rule, ha_history=history)) is None


@pytest.mark.parametrize(
    ("match", "value", "matches"),
    [
        ({"above": 60}, "60.5", True),
        ({"above": 60}, "60", False),
        ({"below": 10}, "9.99", True),
        ({"above": 60}, "unavailable", False),
        ({"below": 10}, "nan", False),
        ({"equals": "on"}, "ON", False),
    ],
)
def test_ha_match_conditions(match, value, matches):
    rule = mk("noise", ha(match=match))
    history = feed([rule], [(at(FRI, 20), value, True)])
    assert (desired(at(FRI, 20), inputs(rule, ha_history=history)) is not None) is matches


def test_an_any_of_rule_holds_while_the_state_moves_between_listed_values_and_after_it_leaves_them():
    rule = mk("order", ha(hold=5, match={"any_of": ["out_for_delivery", "arriving_soon"]}))
    t0, moved, left = at(FRI, 20), at(FRI, 20, 10), at(FRI, 20, 20)
    history = feed([rule], [(t0, "out_for_delivery", True), (moved, "arriving_soon", True), (left, "delivered", True)])
    held = desired(left + timedelta(minutes=4), inputs(rule, ha_history=history))
    assert held.start == t0 and held.until == left + timedelta(minutes=5)
    assert desired(left + timedelta(minutes=5), inputs(rule, ha_history=history)) is None


def test_editing_an_ha_condition_resets_its_tracking():
    old = mk("noise", ha(hold=5))
    new = mk("noise", ha(hold=5, match={"equals": "detected"}))
    history = feed([old], [(at(FRI, 20), "on", True)])
    assert advance_ha(history, [new], {NOISE: "on"}, True, at(FRI, 20, 1)) == {}


# ---- suppression and skip today --------------------------------------------------------------------


def test_a_suppressed_sun_activation_stays_off_until_its_window_ends_and_a_lower_rule_takes_over():
    lower = mk("sched", schedule("18:00", "20:00"), source_id="sky")
    i = inputs(GOLDEN, lower)
    d = desired(at(FRI, 18, 30), i)
    sup = suppression_for(d, i, at(FRI, 18, 30))
    assert sup == Suppression("golden", at(FRI, 18, 15), at(FRI, 19, 15))
    i = replace(i, suppressions=(sup,))
    assert pick(i, at(FRI, 18, 31)) == ("sched", "sky")
    assert pick(replace(i, settings=replace(i.settings, rules=(GOLDEN,))), at(SAT, 18, 20)) == ("golden", "harbor")


def test_ha_suppression_expires_at_local_midnight_for_a_stuck_sensor():
    rule = mk("noise", ha(hold=5))
    t0 = at(FRI, 21)
    history = feed([rule], [(t0, "on", True)])
    i = inputs(rule, ha_history=history)
    sup = suppression_for(desired(t0, i), i, t0 + timedelta(minutes=10))
    assert sup.expires_at == at(SAT, 0)
    i = replace(i, suppressions=(sup,))
    assert desired(at(FRI, 23, 59), i) is None
    assert desired(at(SAT, 0), i).start == t0


def test_ha_suppression_dismissed_after_midnight_lasts_until_the_next_midnight():
    rule = mk("noise", ha(hold=5))
    t0, stop = at(FRI, 23, 30), at(SAT, 0, 30)
    history = feed([rule], [(t0, "on", True), (stop, "on", True)])
    i = inputs(rule, ha_history=history)
    sup = suppression_for(desired(stop, i), i, stop)
    assert sup.expires_at == at(SAT + timedelta(days=1), 0)
    assert desired(stop + timedelta(minutes=1), replace(i, suppressions=(sup,))) is None


def test_ha_suppression_expiry_uses_the_cap_and_a_pending_hold():
    rule = mk("noise", ha(hold=5, max_min=60))
    t0 = at(FRI, 20)
    history = feed([rule], [(t0, "on", True), (t0 + timedelta(minutes=10), "off", True)])
    i = inputs(rule, ha_history=history)
    now = t0 + timedelta(minutes=12)
    assert suppression_for(desired(now, i), i, now).expires_at == t0 + timedelta(minutes=15)


# ---- ETA expiry ---------------------------------------------------------------------------------------

EXPIRES = {"entity": "sensor.order_eta", "attribute": "eta", "after_min": 5}


def expiring(hold=5, max_min=None):
    return {**ha(hold=hold, max_min=max_min), "expires": EXPIRES}


def feed_expiry(rules, steps, history=None):
    """Run advance_held over [(now, state, end)]: `end` is the live T + after_min the runner would read."""
    history = {} if history is None else history
    for now, value, end in steps:
        history = advance_held(history, rules, held_matches({NOISE: value}, True, {}), now, expiry=lambda _t, e=end: e)
    return history


def test_a_rule_ends_at_the_eta_plus_minutes_with_no_state_change_and_wakes_for_it():
    rule = mk("order", expiring())
    t0, end = at(FRI, 20), at(FRI, 20, 35)
    history = feed_expiry([rule], [(t0, "on", end)])
    i = inputs(rule, ha_history=history)
    assert desired(end - timedelta(seconds=1), i).until == end
    assert next_wake(t0, i) == end
    assert desired(end, i) is None


def test_a_later_eta_postpones_the_end():
    rule = mk("order", expiring())
    t0, end, later = at(FRI, 20), at(FRI, 20, 35), at(FRI, 21, 5)
    history = feed_expiry([rule], [(t0, "on", end), (at(FRI, 20, 30), "on", later)])
    i = inputs(rule, ha_history=history)
    assert desired(end, i).until == later
    assert desired(later, i) is None


def test_a_missing_eta_never_expires():
    rule = mk("order", expiring())
    history = feed_expiry([rule], [(at(FRI, 20), "on", None), (at(FRI, 23), "on", None)])
    d = desired(at(FRI, 23), inputs(rule, ha_history=history))
    assert d.start == at(FRI, 20) and d.until is None


def test_an_eta_that_goes_missing_after_it_was_known_stops_expiring():
    rule = mk("order", expiring())
    history = feed_expiry([rule], [(at(FRI, 20), "on", at(FRI, 20, 35)), (at(FRI, 20, 30), "on", None)])
    assert desired(at(FRI, 21), inputs(rule, ha_history=history)).until is None


def test_after_expiry_it_stays_dismissed_even_if_the_eta_moves_later_until_the_match_clears():
    rule = mk("order", expiring())
    t0, end = at(FRI, 20), at(FRI, 20, 35)
    history = feed_expiry([rule], [(t0, "on", end), (end, "on", end), (at(FRI, 21), "on", at(FRI, 22))])
    assert desired(at(FRI, 21), inputs(rule, ha_history=history)) is None
    history = feed_expiry([rule], [(at(FRI, 23), "off", at(FRI, 22)), (at(FRI, 23, 1), "on", at(FRI, 23, 30))], history)
    assert desired(at(FRI, 23, 1), inputs(rule, ha_history=history)).start == at(FRI, 23, 1)


def test_an_eta_already_past_when_the_match_first_holds_does_not_start_the_rule():
    rule = mk("order", expiring())
    history = feed_expiry([rule], [(at(FRI, 20), "on", at(FRI, 19))])
    assert desired(at(FRI, 20), inputs(rule, ha_history=history)) is None
    assert next_wake(at(FRI, 20), inputs(rule, ha_history=history)) is None


def test_a_stale_eta_at_the_start_is_re_read_and_the_show_starts_when_the_eta_moves_into_the_future():
    """The status event can beat the ETA sensor's update, which still holds the previous order's past value."""
    rule = mk("order", expiring())
    t0, fresh_eta, later = at(FRI, 20), at(FRI, 21, 5), at(FRI, 20, 2)
    history = feed_expiry([rule], [(t0, "on", at(FRI, 19))])
    assert desired(t0, inputs(rule, ha_history=history)) is None
    history = feed_expiry([rule], [(later, "on", fresh_eta)], history)
    d = desired(later, inputs(rule, ha_history=history))
    assert d.start == later and d.until == fresh_eta
    assert next_wake(later, inputs(rule, ha_history=history)) == fresh_eta


def test_an_eta_still_past_after_a_restart_stays_hidden_while_the_match_holds():
    rule = mk("order", expiring())
    stale = at(FRI, 19)
    history = feed_expiry([rule], [(at(FRI, 20), "on", stale), (at(FRI, 20, 30), "on", stale), (at(FRI, 22), "on", stale)])
    assert desired(at(FRI, 22), inputs(rule, ha_history=history)) is None


def test_a_stale_eta_that_goes_unreadable_lets_the_show_start():
    rule = mk("order", expiring())
    history = feed_expiry([rule], [(at(FRI, 20), "on", at(FRI, 19)), (at(FRI, 20, 1), "on", None)])
    assert desired(at(FRI, 20, 1), inputs(rule, ha_history=history)).start == at(FRI, 20, 1)


def test_a_stale_start_is_dropped_by_a_clear_like_any_other_track():
    rule = mk("order", expiring())
    history = feed_expiry([rule], [(at(FRI, 20), "on", at(FRI, 19)), (at(FRI, 20, 1), "off", at(FRI, 19))])
    assert history == {}


def test_the_earliest_of_hold_cap_and_expiry_wins():
    rule = mk("order", expiring(hold=5, max_min=60))
    t0 = at(FRI, 20)
    far = feed_expiry([rule], [(t0, "on", t0 + timedelta(minutes=90))])
    assert desired(t0, inputs(rule, ha_history=far)).until == t0 + timedelta(minutes=60)  # the cap
    soon = feed_expiry([rule], [(t0, "on", t0 + timedelta(minutes=20))])
    assert desired(t0, inputs(rule, ha_history=soon)).until == t0 + timedelta(minutes=20)  # the expiry
    cleared = feed_expiry([rule], [(t0, "on", t0 + timedelta(minutes=20)), (t0 + timedelta(minutes=10), "off", None)])
    assert desired(t0 + timedelta(minutes=11), inputs(rule, ha_history=cleared)).until == t0 + timedelta(minutes=15)


def test_a_dismissal_does_not_lapse_when_the_eta_moves_later():
    rule = mk("order", expiring())
    t0, end = at(FRI, 20), at(FRI, 20, 35)
    history = feed_expiry([rule], [(t0, "on", end)])
    now = at(FRI, 20, 10)
    i = inputs(rule, ha_history=history)
    sup = suppression_for(desired(now, i), i, now)
    assert sup.expires_at == at(SAT, 0)
    later = feed_expiry([rule], [(at(FRI, 20, 30), "on", at(FRI, 21, 5))], history)
    assert desired(at(FRI, 20, 40), replace(inputs(rule, ha_history=later), suppressions=(sup,))) is None


def test_manual_play_is_never_suppressed():
    i = inputs(manual=Manual("sky", at(FRI, 18), at(FRI, 19)))
    assert suppression_for(desired(at(FRI, 18, 5), i), i, at(FRI, 18, 5)) is None


def test_skip_today_blocks_every_rule_but_not_manual_play():
    skip = next_local_midnight(at(FRI, 18, 30), TZ)
    assert skip == at(SAT, 0)
    i = inputs(GOLDEN, mk("late", schedule("23:00", "01:00")), skip_until=skip)
    assert pick(i, at(FRI, 18, 30)) is None
    assert pick(i, at(FRI, 23, 30)) is None
    assert pick(i, at(SAT, 0, 30)) == ("late", "harbor")
    with_manual = replace(i, manual=Manual("sky", at(FRI, 18, 30), at(FRI, 19, 30)))
    assert pick(with_manual, at(FRI, 18, 40)) == (MANUAL, "sky")


# ---- next_wake and next_fire --------------------------------------------------------------------------


def test_next_wake_is_the_next_window_edge():
    i = inputs(GOLDEN)
    assert next_wake(at(FRI, 12), i) == at(FRI, 18, 15)
    assert next_wake(at(FRI, 18, 15), i) == at(FRI, 19, 15)
    assert next_wake(at(FRI, 19, 15), i) == at(SAT, 18, 15)


def test_next_wake_includes_hold_cap_suppression_skip_and_manual_edges():
    rule = mk("noise", ha(hold=5, max_min=60))
    t0 = at(FRI, 20)
    history = feed([rule], [(t0, "on", True), (t0 + timedelta(minutes=10), "off", True)])
    assert next_wake(t0 + timedelta(minutes=11), inputs(rule, ha_history=history)) == t0 + timedelta(minutes=15)
    history = feed([rule], [(t0, "on", True)])
    assert next_wake(t0 + timedelta(minutes=1), inputs(rule, ha_history=history)) == t0 + timedelta(minutes=60)
    sup = Suppression("x", t0, t0 + timedelta(minutes=7))
    assert next_wake(t0, inputs(suppressions=(sup,))) == t0 + timedelta(minutes=7)
    assert next_wake(t0, inputs(skip_until=at(SAT, 0))) == at(SAT, 0)
    assert next_wake(t0, inputs(manual=Manual("sky", t0, t0 + timedelta(hours=1)))) == t0 + timedelta(hours=1)
    assert next_wake(t0, inputs()) is None


def test_next_wake_includes_active_hours_edges():
    rule = mk("night", schedule("18:00", "08:00"), active_hours={"start": "19:00", "end": "07:00"})
    assert next_wake(at(FRI, 18, 30), inputs(rule)) == at(FRI, 19)
    assert next_wake(at(FRI, 20), inputs(rule)) == at(SAT, 7)


def test_desired_is_constant_between_wakes_over_48_hours():
    """The invariant the runner relies on: sleeping until next_wake never misses a change."""
    history = feed([mk("noise", ha(hold=5, max_min=90))],
                   [(at(FRI, 2), "on", True), (at(FRI, 3), "off", True)])
    i = inputs(
        mk("sched", schedule("18:30", "19:00", days=["fri", "sun"]), source_id="sky"),
        mk("night", schedule("22:00", "02:00"), active_hours={"start": "23:00", "end": "01:30"}),
        GOLDEN,
        mk("morning", {"type": "sun", "event": "golden_hour_morning", "start_offset_min": -15,
                       "end_offset_min": 15}),
        mk("noise", ha(hold=5, max_min=90)),
        ha_history=history,
        suppressions=(Suppression("golden", at(SAT, 18, 15), at(SAT, 19, 15)),),
        skip_until=at(FRI, 6),
        manual=Manual("sky", at(FRI, 10), at(FRI, 11)),
    )
    now, end = at(FRI, 0), at(FRI, 0) + timedelta(hours=48)
    changes = 0
    while now < end:
        wake = next_wake(now, i) or end
        assert wake > now
        expected = desired(now, i)
        t = now + timedelta(minutes=1)
        while t < min(wake, end):
            assert desired(t, i) == expected, (now, t, wake)
            t += timedelta(minutes=1)
        now, changes = wake, changes + 1
    assert changes > 10


def test_next_fire_names_the_earliest_timed_rule():
    i = inputs(mk("late", schedule("22:00", "23:00")), GOLDEN)
    nf = next_fire(at(FRI, 12), i)
    assert (nf.rule_id, nf.at) == ("golden", at(FRI, 18, 15))
    nf = next_fire(at(FRI, 18, 30), i)  # golden is playing; late is next
    assert (nf.rule_id, nf.at) == ("late", at(FRI, 22))


def test_next_fire_respects_active_hours_and_skip_today():
    rule = mk("night", schedule("18:00", "08:00"), active_hours={"start": "19:00", "end": "07:00"})
    assert next_fire(at(FRI, 12), inputs(rule)).at == at(FRI, 19)
    nf = next_fire(at(FRI, 12), inputs(GOLDEN, skip_until=at(SAT, 0)))
    assert nf.at == at(SAT, 18, 15)


def test_next_fire_is_waiting_on_sensor_when_only_ha_rules_remain():
    nf = next_fire(at(FRI, 12), inputs(mk("noise", ha())))
    assert (nf.rule_id, nf.at) == ("noise", None)
    assert next_fire(at(FRI, 12), inputs(GOLDEN, enabled=False)) is None


def test_rule_outlook_gives_each_enabled_rule_its_next_start_in_priority_order():
    late = mk("late", schedule("22:00", "23:00"))
    off = mk("off", schedule("20:00", "21:00"), enabled=False)
    noise = mk("noise", ha())
    out = rule_outlook(at(FRI, 18, 30), inputs(GOLDEN, noise, late, off))
    assert [(o.rule_id, o.at) for o in out] == [("golden", at(SAT, 18, 15)), ("noise", None), ("late", at(FRI, 22))]
    out = rule_outlook(at(FRI, 12), inputs(GOLDEN, late, skip_until=at(SAT, 0)))
    assert [(o.rule_id, o.at) for o in out] == [("golden", at(SAT, 18, 15)), ("late", at(SAT, 22))]


# ---- Now Playing (the shared held-trigger path) -------------------------------------------------------

from director.now_playing_state import NpState  # noqa: E402

LIVING = "living-room"


def np_trigger(apps=(), hold=5, max_min=None, device=LIVING):
    return {"type": "now_playing", "device_id": device, "apps": list(apps), "hold_after_min": hold, "max_min": max_min}


def np_state(play_state="playing", app_id="com.apple.TVWatchList", status="connected"):
    return NpState(status=status, play_state=play_state, app_id=app_id)


def np_feed(rules, steps, history=None):
    """Run advance_held over [(now, NpState | None)] for the living-room Apple TV."""
    history = {} if history is None else history
    for now, state in steps:
        devices = {} if state is None else {LIVING: state}
        history = advance_held(history, rules, held_matches({}, False, devices), now)
    return history


@pytest.mark.parametrize(
    ("state", "apps", "matches"),
    [
        (np_state("playing"), (), True),
        (np_state("seeking"), (), True),  # a scrub or a buffer isn't a stop
        (np_state("loading"), (), True),
        (np_state("paused"), (), False),
        (np_state("idle"), (), False),
        (np_state("stopped"), (), False),
        (np_state("unknown", status="connecting"), (), False),
        (np_state("playing", status="connecting"), (), False),
        (np_state("playing", status="needs_repair"), (), False),
        (None, (), False),
        (np_state("playing", app_id="com.netflix.Netflix"), ("com.netflix.Netflix", "com.apple.TVWatchList"), True),
        (np_state("playing", app_id="com.google.ios.youtube"), ("com.netflix.Netflix",), False),
        (np_state("playing", app_id=None), ("com.netflix.Netflix",), False),
        (np_state("playing", app_id=None), (), True),
    ],
)
def test_now_playing_matches_while_connected_and_playing_in_an_allowed_app(state, apps, matches):
    rule = mk("tv", np_trigger(apps))
    history = np_feed([rule], [(at(FRI, 20), state)])
    assert (desired(at(FRI, 20), inputs(rule, ha_history=history)) is not None) is matches


def test_a_pause_holds_the_now_playing_rule_then_it_ends():
    rule = mk("tv", np_trigger(hold=5), source_id="sky")
    t0, paused = at(FRI, 20), at(FRI, 20, 30)
    history = np_feed([rule], [(t0, np_state()), (paused, np_state("paused"))])
    i = inputs(rule, ha_history=history)
    held = desired(paused + timedelta(minutes=4), i)
    assert held.start == t0 and held.until == paused + timedelta(minutes=5)
    assert next_wake(paused, i) == paused + timedelta(minutes=5)
    assert desired(paused + timedelta(minutes=5), i) is None


def test_switching_to_an_app_outside_the_filter_starts_the_hold():
    rule = mk("tv", np_trigger(("com.netflix.Netflix",), hold=2))
    t0 = at(FRI, 20)
    history = np_feed([rule], [(t0, np_state(app_id="com.netflix.Netflix")),
                               (t0 + timedelta(minutes=10), np_state(app_id="com.google.ios.youtube"))])
    assert history[rule.trigger].cleared_at == t0 + timedelta(minutes=10)


def test_a_now_playing_cap_rearms_only_after_playback_stops():
    rule = mk("tv", np_trigger(hold=5, max_min=60))
    t0 = at(FRI, 20)
    history = np_feed([rule], [(t0, np_state()), (t0 + timedelta(minutes=61), np_state())])
    assert desired(t0 + timedelta(minutes=61), inputs(rule, ha_history=history)) is None
    history = np_feed([rule], [(t0 + timedelta(minutes=70), np_state("paused")),
                               (t0 + timedelta(minutes=71), np_state())], history)
    assert desired(t0 + timedelta(minutes=71), inputs(rule, ha_history=history)).start == t0 + timedelta(minutes=71)


def test_ha_and_now_playing_rules_track_side_by_side():
    noise, tv = mk("noise", ha(hold=5)), mk("tv", np_trigger(), source_id="sky")
    t0 = at(FRI, 20)
    history = advance_held({}, [noise, tv], held_matches({NOISE: "on"}, True, {LIVING: np_state()}), t0)
    assert set(history) == {noise.trigger, tv.trigger}
    history = advance_held(history, [noise, tv], held_matches({NOISE: "off"}, True, {LIVING: np_state()}),
                           t0 + timedelta(minutes=1))
    assert history[noise.trigger].cleared_at == t0 + timedelta(minutes=1) and history[tv.trigger].cleared_at is None


def test_now_playing_rules_wait_on_the_apple_tv_in_the_outlook():
    rule = mk("tv", np_trigger())
    i = inputs(rule)
    assert [(o.rule_id, o.at) for o in rule_outlook(at(FRI, 20), i)] == [("tv", None)]
    assert next_fire(at(FRI, 20), i).at is None


def test_dismissing_a_now_playing_activation_suppresses_it_until_the_hold_ends():
    rule = mk("tv", np_trigger(hold=5))
    t0, paused = at(FRI, 20), at(FRI, 20, 10)
    history = np_feed([rule], [(t0, np_state()), (paused, np_state("paused"))])
    i = inputs(rule, ha_history=history)
    sup = suppression_for(desired(paused, i), i, paused)
    assert sup == Suppression("tv", t0, paused + timedelta(minutes=5))


# ---- Now Playing from an HA media player -------------------------------------------------------

HA_PLAYER = "media_player.kitchen_speaker"


def ha_np_trigger(apps=()):
    return {"type": "now_playing", "entity_id": HA_PLAYER, "apps": list(apps), "hold_after_min": 5, "max_min": None}


def ha_matches(trigger: dict, state) -> bool:
    rule = mk("speaker", trigger)
    history = advance_held({}, [rule], held_matches({}, True, {HA_PLAYER: state}), at(FRI, 20))
    return desired(at(FRI, 20), inputs(rule, ha_history=history)) is not None


@pytest.mark.parametrize(("app_id", "app_name", "apps", "matches"), [
    ("ha.kitchen_speaker", "Spotify", ("Spotify",), True),
    ("com.spotify.client", "Spotify", ("com.spotify.client",), True),
    ("com.spotify.client", "Spotify", ("Spotify",), True),
    ("ha.kitchen_speaker", "Radio", ("Spotify",), False),
    ("ha.kitchen_speaker", None, ("Spotify",), False),
    ("ha.kitchen_speaker", "Radio", (), True),
])
def test_an_ha_trigger_matches_on_the_app_id_or_the_app_name(app_id, app_name, apps, matches):
    state = NpState(status="connected", play_state="playing", app_id=app_id, app_name=app_name, title="Tidewater")
    assert ha_matches(ha_np_trigger(apps), state) is matches


def test_an_apple_tv_trigger_still_ignores_the_app_name():
    rule = mk("tv", np_trigger(("com.netflix.Netflix",)))
    state = NpState(status="connected", play_state="playing", app_id="com.other.App", app_name="com.netflix.Netflix")
    history = np_feed([rule], [(at(FRI, 20), state)])
    assert desired(at(FRI, 20), inputs(rule, ha_history=history)) is None


def test_an_untitled_ha_player_does_not_match():
    from director.ha import EntityData
    from director.ha_media import to_event
    from director.now_playing_state import reduce

    untitled = EntityData("playing", {"friendly_name": "Kitchen Speaker", "app_name": "Spotify"})
    state, _ = reduce(NpState(), to_event(HA_PLAYER, untitled, True, at(FRI, 20)), {})
    assert not ha_matches(ha_np_trigger(), state)
    titled = EntityData("playing", {**untitled.attributes, "media_title": "Tidewater"})
    state, _ = reduce(state, to_event(HA_PLAYER, titled, True, at(FRI, 20)), {})
    assert ha_matches(ha_np_trigger(("Spotify",)), state)


# ---- weather (the shared held-trigger path) ------------------------------------------------------------


def weather_trigger(hold=5, max_min=None):
    return {"type": "weather", "condition": "alert", "min_severity": "severe",
            "hold_after_min": hold, "max_min": max_min}


def weather_feed(rules, steps, history=None):
    """Run advance_held over [(now, matches)] with the weather callable answering `matches`."""
    history = {} if history is None else history
    for now, wet in steps:
        history = advance_held(history, rules, held_matches({}, False, {}, lambda _trigger: wet), now)
    return history


def test_a_weather_trigger_is_decided_by_the_weather_callable_whether_or_not_home_assistant_is_connected():
    rule = mk("storm", weather_trigger())
    seen = []
    matches = held_matches({}, False, {}, lambda trigger: seen.append(trigger) or True)
    assert matches(rule.trigger) is True and seen == [rule.trigger]
    assert held_matches({}, True, {})(rule.trigger) is False  # no weather source wired: never matches


def test_a_weather_rule_holds_after_it_clears_then_ends():
    rule = mk("storm", weather_trigger(hold=5), source_id="sky")
    t0, clear = at(FRI, 20), at(FRI, 20, 10)
    history = weather_feed([rule], [(t0, True), (clear, False)])
    i = inputs(rule, ha_history=history)
    held = desired(clear + timedelta(minutes=4), i)
    assert held.start == t0 and held.until == clear + timedelta(minutes=5)
    assert next_wake(clear, i) == clear + timedelta(minutes=5)
    assert desired(clear + timedelta(minutes=5), i) is None


def test_a_weather_rule_is_capped_by_max_min_and_waits_for_a_clear():
    rule = mk("storm", weather_trigger(hold=5, max_min=30))
    t0 = at(FRI, 20)
    history = weather_feed([rule], [(t0, True)])
    assert desired(t0 + timedelta(minutes=29), inputs(rule, ha_history=history)).until == t0 + timedelta(minutes=30)
    history = weather_feed([rule], [(t0 + timedelta(minutes=30), True)], history)
    assert desired(t0 + timedelta(minutes=30), inputs(rule, ha_history=history)) is None


def test_a_weather_rule_waits_on_its_source_in_the_outlook():
    rule = mk("storm", weather_trigger())
    assert [(o.rule_id, o.at) for o in rule_outlook(at(FRI, 12), inputs(rule))] == [("storm", None)]


# ---- sports (the shared held-trigger path, zero hold) --------------------------------------------------

from director.evaluator import sports_matches  # noqa: E402
from director.ha import EntityData  # noqa: E402

TEAM = "sports.nba_18"
SPORTS = {"type": "sports", "team": TEAM}


def board(state):
    """A scores reader with one team's state (None: no entity, as for a stale or not yet polled board)."""
    return lambda team: None if state is None else EntityData(state, {"team_id": "18"})


def sports_feed(rules, steps, history=None):
    """Run advance_held over [(now, team state | None)] with the sports callable reading that state."""
    history = {} if history is None else history
    for now, state in steps:
        reader = board(state)
        matches = held_matches({}, False, {}, sports=lambda trigger: sports_matches(trigger, reader(trigger.team)))
        history = advance_held(history, rules, matches, now)
    return history


def sports_active(rule, history, now):
    return desired(now, inputs(rule, ha_history=history)) is not None


@pytest.mark.parametrize(("state", "live"), [("IN", True), ("PRE", False), ("POST", False), ("NOT_FOUND", False),
                                             (None, False)])
def test_a_sports_trigger_matches_only_a_live_game(state, live):
    rule = mk("game", SPORTS)
    assert sports_matches(rule.trigger, None if state is None else EntityData(state, {})) is live


def test_a_sports_rule_turns_active_when_the_game_goes_live_and_inactive_the_tick_it_ends():
    rule = mk("game", SPORTS)
    start, end = at(FRI, 19), at(FRI, 21)
    history = sports_feed([rule], [(at(FRI, 18), "PRE")])
    assert not sports_active(rule, history, at(FRI, 18))
    history = sports_feed([rule], [(start, "IN")], history)
    assert desired(start, inputs(rule, ha_history=history)).start == start
    history = sports_feed([rule], [(end, "POST")], history)  # the final linger is not live: no hold after it
    assert not sports_active(rule, history, end)


def test_a_game_that_is_not_found_is_inactive():
    rule = mk("game", SPORTS)
    assert not sports_active(rule, sports_feed([rule], [(at(FRI, 19), "NOT_FOUND")]), at(FRI, 19))


def test_a_stale_board_is_inactive_and_a_live_game_re_arms_after_it():
    rule = mk("game", SPORTS)
    t0, gap, back = at(FRI, 19), at(FRI, 19, 30), at(FRI, 20)
    history = sports_feed([rule], [(t0, "IN"), (gap, None)])
    assert not sports_active(rule, history, gap)
    history = sports_feed([rule], [(back, "IN")], history)
    assert desired(back, inputs(rule, ha_history=history)).start == back


def test_without_a_scores_reader_a_sports_rule_never_matches():
    rule = mk("game", SPORTS)
    assert held_matches({}, True, {})(rule.trigger) is False


# ---- ha_event pop-ups ---------------------------------------------------------------------------------

BELL = "event.doorbell"
BELL_TRIGGER = {"type": "ha_event", "entity_id": BELL, "event_types": None, "show_for_s": 30}


def popup_rule(id="bell", source_id="sky", **kw) -> Rule:
    return mk(id, {**BELL_TRIGGER, **kw.pop("trigger", {})}, source_id=source_id, **kw)


def fire(popups, rules, now, entity_id=BELL, before="2026-12-15T10:00:00", after="2026-12-15T10:05:00", **attrs):
    return record_fire(popups, rules, entity_id, EntityData(before, {}), EntityData(after, attrs), now)


def popups_for(rule, start, last_fire=None):
    return {rule.trigger: PopUp(start, start if last_fire is None else last_fire)}


T0 = at(FRI, 12)


def test_a_fire_makes_the_rule_eligible_for_show_for_seconds():
    rule = popup_rule()
    popups = fire({}, (rule,), T0)
    i = inputs(rule, popups=popups)
    assert desired(T0, i) == Desired("bell", "sky", T0, T0 + timedelta(seconds=30))
    assert pick(i, T0 + timedelta(seconds=29)) == ("bell", "sky")
    assert pick(i, T0 + timedelta(seconds=30)) is None


def test_no_fire_means_no_pop_up():
    assert pick(inputs(popup_rule()), T0) is None


def test_a_refire_extends_the_window_and_keeps_the_activation_key():
    rule = popup_rule()
    first = desired(T0 + timedelta(seconds=10), inputs(rule, popups=fire({}, (rule,), T0)))
    again = fire(fire({}, (rule,), T0), (rule,), T0 + timedelta(seconds=20))
    extended = desired(T0 + timedelta(seconds=25), inputs(rule, popups=again))
    assert extended.key == first.key
    assert extended.until == T0 + timedelta(seconds=50)


def test_a_fire_after_the_window_ended_opens_a_new_activation():
    rule = popup_rule()
    old = fire({}, (rule,), T0)
    later = T0 + timedelta(seconds=45)
    new = fire(old, (rule,), later)
    assert new[rule.trigger] == PopUp(later, later)


def test_record_fire_drops_closed_windows_and_removed_rules():
    rule, other = popup_rule(), popup_rule("other", trigger={"entity_id": "event.other"})
    popups = {**popups_for(rule, T0), **popups_for(other, T0)}
    out = fire(popups, (rule,), T0 + timedelta(seconds=40), entity_id="event.elsewhere")
    assert out == {}


def test_record_fire_ignores_a_change_that_does_not_fire():
    rule = popup_rule(trigger={"event_types": ["person"]})
    assert fire({}, (rule,), T0, event_type="vehicle") == {}
    assert fire({}, (rule,), T0, event_type="person") != {}


def test_next_wake_is_the_end_of_the_window():
    rule = popup_rule()
    i = inputs(rule, popups=fire({}, (rule,), T0))
    assert next_wake(T0, i) == T0 + timedelta(seconds=30)
    assert next_wake(T0 + timedelta(seconds=30), i) is None


def test_a_pop_up_outranks_a_live_play_now_and_a_takeover_rule_above_it():
    takeover = mk("sched", schedule("11:00", "13:00"), source_id="harbor")
    rule = popup_rule()
    manual = Manual("harbor", T0 - timedelta(minutes=1), T0 + timedelta(minutes=10))
    i = inputs(takeover, rule, manual=manual, popups=fire({}, (rule,), T0))
    assert pick(i, T0) == ("bell", "sky")


def test_two_eligible_pop_ups_resolve_in_list_order():
    first, second = popup_rule("first", "harbor"), popup_rule("second", "sky", trigger={"entity_id": "event.other"})
    popups = {**popups_for(first, T0), **popups_for(second, T0)}
    assert pick(inputs(first, second, popups=popups), T0) == ("first", "harbor")
    assert pick(inputs(second, first, popups=popups), T0) == ("second", "sky")


def test_play_now_resumes_when_the_pop_up_expires_while_it_is_unexpired():
    rule = popup_rule()
    manual = Manual("harbor", T0 - timedelta(minutes=1), T0 + timedelta(minutes=10))
    i = inputs(rule, manual=manual, popups=fire({}, (rule,), T0))
    after = T0 + timedelta(seconds=31)
    d = desired(after, i)
    assert (d.rule_id, d.source_id) == (MANUAL, "harbor") and d.start == manual.start


def test_play_now_that_expired_during_the_pop_up_does_not_resume():
    rule = popup_rule()
    manual = Manual("harbor", T0 - timedelta(minutes=1), T0 + timedelta(seconds=10))
    i = inputs(rule, GOLDEN, manual=manual, popups=fire({}, (rule,), T0))
    assert pick(i, T0 + timedelta(seconds=5)) == ("bell", "sky")
    assert pick(i, T0 + timedelta(seconds=31)) is None


@pytest.mark.parametrize("gate", [
    {"enabled": False},
    {"active_hours": {"start": "20:00", "end": "22:00"}},
], ids=["disabled", "outside active hours"])
def test_a_gated_rule_does_not_pop_up(gate):
    rule = popup_rule(**gate)
    assert pick(inputs(rule, popups=fire({}, (rule,), T0)), T0) is None


def test_skip_today_blocks_a_pop_up():
    rule = popup_rule()
    i = inputs(rule, popups=fire({}, (rule,), T0), skip_until=at(SAT, 0))
    assert pick(i, T0) is None


def test_active_hours_end_clips_the_window():
    rule = popup_rule(active_hours={"start": "11:00", "end": "12:00"})
    i = inputs(rule, popups=fire({}, (rule,), at(FRI, 11, 59, 50)))
    assert desired(at(FRI, 11, 59, 55), i).until == at(FRI, 12)


def test_a_dismissed_pop_up_stays_dropped_on_a_refire_and_plays_in_the_next_window():
    rule = popup_rule()
    popups = fire({}, (rule,), T0)
    i = inputs(rule, popups=popups)
    d = desired(T0, i)
    sup = suppression_for(d, i, T0)
    assert sup == Suppression("bell", T0, next_local_midnight(T0, TZ))
    refire = fire(popups, (rule,), T0 + timedelta(seconds=20))
    assert pick(inputs(rule, popups=refire, suppressions=(sup,)), T0 + timedelta(seconds=25)) is None
    next_window = fire(refire, (rule,), T0 + timedelta(seconds=120))
    assert pick(inputs(rule, popups=next_window, suppressions=(sup,)), T0 + timedelta(seconds=121)) == ("bell", "sky")


def test_a_pop_up_rule_is_waiting_on_its_sensor_in_the_outlook_and_next_fire():
    rule = popup_rule()
    assert rule_outlook(T0, inputs(rule)) == (Outlook("bell", None),)
    nf = next_fire(T0, inputs(rule))
    assert (nf.rule_id, nf.at, nf.window) == ("bell", None, None)
