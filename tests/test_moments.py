"""Moments: when a card's ha_state rules would have shown it, derived from recorded history."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from director.evaluator import Moment, card_moments, ha_moments
from director.ha import HistoryRecord
from director.rules import HaStateTrigger, Rule

TZ = ZoneInfo("America/New_York")
T0 = datetime(2026, 12, 5, 20, 0, tzinfo=timezone.utc)
ENTITY = "sensor.delivery_status"
UNTIL = T0 + timedelta(hours=6)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def rec(minutes: float, state: str) -> HistoryRecord:
    return HistoryRecord(at(minutes), state, {})


def trig(match=None, hold=5, max_min=None, entity=ENTITY) -> HaStateTrigger:
    return HaStateTrigger.model_validate({"type": "ha_state", "entity_id": entity,
                                          "match": match or {"equals": "on"},
                                          "hold_after_min": hold, "max_min": max_min})


def moments(records, **kw):
    return ha_moments(trig(**kw), records, UNTIL)


def test_equals_match_makes_a_moment_that_ends_after_the_hold():
    assert moments([rec(0, "off"), rec(10, "on"), rec(30, "off")]) == ((at(10), at(35)),)


def test_two_listed_any_of_values_in_a_row_are_one_moment():
    got = moments([rec(0, "preparing"), rec(10, "out_for_delivery"), rec(20, "arriving_soon"), rec(30, "delivered")],
                  match={"any_of": ["out_for_delivery", "arriving_soon"]})
    assert got == ((at(10), at(35)),)


def test_numeric_match_uses_the_rule_comparison_and_ignores_non_numeric_states():
    got = moments([rec(0, "unavailable"), rec(10, "30"), rec(20, "unknown"), rec(40, "10")],
                  match={"above": 25}, hold=0)
    assert got == ((at(10), at(20)),)


def test_rematch_inside_the_hold_merges_into_one_moment():
    got = moments([rec(0, "on"), rec(10, "off"), rec(12, "on"), rec(30, "off")])
    assert got == ((at(0), at(35)),)


def test_rematch_after_the_hold_is_a_second_moment():
    got = moments([rec(0, "on"), rec(10, "off"), rec(20, "on"), rec(30, "off")])
    assert got == ((at(0), at(15)), (at(20), at(35)))


def test_a_moment_with_no_hold_ends_when_the_state_clears():
    assert moments([rec(0, "on"), rec(10, "off")], hold=0) == ((at(0), at(10)),)


def test_max_min_cuts_the_moment_and_a_continued_match_does_not_restart_it():
    got = moments([rec(0, "on"), rec(50, "on"), rec(60, "on")], max_min=20)
    assert got == ((at(0), at(20)),)


def test_a_clear_after_the_cap_rearms_the_next_match():
    got = moments([rec(0, "on"), rec(30, "off"), rec(40, "on")], max_min=20, hold=0)
    assert got == ((at(0), at(20)), (at(40), at(60)))


def test_a_moment_still_matching_at_until_is_in_progress():
    assert moments([rec(0, "off"), rec(300, "on")]) == ((at(300), None),)


def test_a_pending_hold_at_until_is_in_progress():
    assert moments([rec(0, "on"), rec(358, "off")]) == ((at(0), None),)


def test_a_cap_after_until_is_in_progress():
    assert moments([rec(300, "on")], max_min=120) == ((at(300), None),)


def test_empty_history_has_no_moments():
    assert moments([]) == ()


def test_records_after_until_are_ignored():
    assert moments([rec(0, "off"), rec(400, "on")]) == ()


def rule(id, source="delivery", entity=ENTITY, enabled=True, active_hours=None, trigger=None):
    return Rule.model_validate({
        "id": id, "name": id.title(), "enabled": enabled, "source_id": source, "active_hours": active_hours,
        "trigger": trigger or {"type": "ha_state", "entity_id": entity, "match": {"equals": "on"},
                               "hold_after_min": 0, "max_min": None}})


def card(rules, records, limit=50, until=UNTIL):
    return card_moments(rules, "delivery", records, until, TZ, limit=limit)


def test_card_moments_merge_rules_newest_first_and_name_the_rule():
    other = "sensor.other"
    rules = [rule("a", entity=ENTITY), rule("b", entity=other)]
    got = card(rules, {ENTITY: [rec(0, "on"), rec(10, "off")], other: [rec(0, "off"), rec(50, "on"), rec(60, "off")]})
    assert got == (Moment("b", "B", at(50), at(60)), Moment("a", "A", at(0), at(10)))


def test_card_moments_ignore_other_sources_and_non_ha_rules_but_not_disabled_rules():
    schedule = {"type": "schedule", "days": ["mon"], "start": "09:00", "end": "10:00"}
    rules = [rule("other", source="elsewhere"), rule("timed", trigger=schedule), rule("off", enabled=False)]
    got = card(rules, {ENTITY: [rec(0, "on"), rec(10, "off")]})
    assert [m.rule_id for m in got] == ["off"]


def test_card_moments_keep_the_newest_fifty():
    records = [rec(m, s) for i in range(60) for m, s in ((i * 20, "on"), (i * 20 + 10, "off"))]
    got = card([rule("a")], {ENTITY: records}, limit=50, until=T0 + timedelta(days=2))
    assert len(got) == 50 and got[0].start == at(59 * 20) and got[-1].start == at(10 * 20)


def test_card_moments_with_no_rules_or_no_records_are_empty():
    assert card([], {ENTITY: [rec(0, "on")]}) == ()
    assert card([rule("a")], {}) == ()


def test_card_moments_are_clipped_to_the_rules_active_hours():
    # 20:00Z is 15:00 New York; active 16:00–17:00 local = 21:00–22:00Z.
    rules = [rule("a", active_hours={"start": "16:00", "end": "17:00"})]
    got = card(rules, {ENTITY: [rec(0, "on"), rec(180, "off")]})
    assert got == (Moment("a", "A", at(60), at(120)),)


def test_a_moment_wholly_outside_active_hours_disappears():
    rules = [rule("a", active_hours={"start": "20:00", "end": "22:00"})]
    assert card(rules, {ENTITY: [rec(0, "on"), rec(60, "off")]}) == ()


def test_clipping_keeps_an_in_progress_moment_open_when_active_hours_outlast_until():
    rules = [rule("a", active_hours={"start": "10:00", "end": "23:00"})]
    assert card(rules, {ENTITY: [rec(0, "on")]}) == (Moment("a", "A", at(0), None),)
