"""Which activity shows: priority, disabled entries, stale or broken data, default conditions, and the reason log."""

import logging
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

from director.activities.model import Activity
from director.activities.select import Inactive, ReasonLog, Selected, select
from director.ha import EntityData

NOW = datetime(2026, 12, 10, 21, 0, tzinfo=timezone.utc)


def ent(state="on", last_changed=None, **attributes) -> EntityData:
    return EntityData(state, MappingProxyType(attributes), last_changed)


class Ha:
    def __init__(self, **entities: EntityData) -> None:
        self.data = {k.replace("__", "."): v for k, v in entities.items()}

    def entity(self, entity_id):
        return self.data.get(entity_id)


def text(id="note", entity="sensor.note", enabled=True, when=None) -> Activity:
    return Activity(id=id, name=id, enabled=enabled, entity=entity, template={"type": "text", "title": "T"},
                    active_when=None if when is None else {"type": "ha_state", "entity_id": when[0],
                                                           "match": {"equals": when[1]}, "hold_after_min": 5,
                                                           "max_min": None})


def rain(id="rain", entity="sensor.rain", attribute="forecast") -> Activity:
    return Activity(id=id, name=id, enabled=True, entity=entity, template={"type": "rain", "attribute": attribute})


def score(id="game", entity="sensor.game") -> Activity:
    return Activity(id=id, name=id, enabled=True, entity=entity, template={"type": "score"})


def forecast(start: datetime, mm: float, minutes: int = 60) -> list[dict]:
    return [{"datetime": (start + timedelta(minutes=i)).isoformat(), "precipitation": mm} for i in range(minutes)]


def test_the_first_active_activity_in_list_order_wins():
    ha = Ha(sensor__a=ent(), sensor__b=ent())
    got = select((text("a", "sensor.a"), text("b", "sensor.b")), ha, NOW)
    assert isinstance(got, Selected) and got.activity.id == "a"


def test_a_disabled_activity_is_skipped_without_a_reason():
    ha = Ha(sensor__a=ent(), sensor__b=ent())
    got = select((text("a", "sensor.a", enabled=False), text("b", "sensor.b")), ha, NOW)
    assert got.activity.id == "b" and got.skipped == ()


def test_nothing_to_show_is_inactive_with_no_reasons():
    assert select((), Ha(), NOW) == Inactive(())
    assert select((text(enabled=False),), Ha(sensor__note=ent()), NOW) == Inactive(())


def test_a_condition_that_does_not_hold_means_inactive():
    ha = Ha(sensor__note=ent(), cover__garage=ent("closed"))
    a = text(when=("cover.garage", "open"))
    assert select((a,), ha, NOW) == Inactive(())
    assert select((a,), Ha(sensor__note=ent(), cover__garage=ent("open")), NOW).activity is a


def test_an_any_of_condition_holds_for_any_listed_state():
    a = Activity(id="note", name="note", enabled=True, entity="sensor.note", template={"type": "text", "title": "T"},
                 active_when={"type": "ha_state", "entity_id": "cover.garage",
                              "match": {"any_of": ["open", "opening"]}, "hold_after_min": 5, "max_min": None})
    for state, shown in (("opening", True), ("open", True), ("closed", False)):
        got = select((a,), Ha(sensor__note=ent(), cover__garage=ent(state)), NOW)
        assert isinstance(got, Selected) is shown


def test_an_unavailable_or_unknown_or_missing_entity_is_inactive_with_a_reason():
    for state in ("unavailable", "unknown"):
        got = select((text(),), Ha(sensor__note=ent(state)), NOW)
        assert isinstance(got, Inactive) and [r.activity_id for r in got.reasons] == ["note"]
        assert state in got.reasons[0].text
    assert isinstance(select((text(),), Ha(), NOW), Inactive)


def test_an_unavailable_condition_entity_is_inactive_with_a_reason():
    got = select((text(when=("cover.garage", "open")),), Ha(sensor__note=ent(), cover__garage=ent("unavailable")), NOW)
    assert isinstance(got, Inactive) and "cover.garage" in got.reasons[0].text


def test_a_broken_entry_falls_through_to_the_next_and_keeps_its_reason():
    ha = Ha(sensor__a=ent("unavailable"), sensor__b=ent())
    got = select((text("a", "sensor.a"), text("b", "sensor.b")), ha, NOW)
    assert got.activity.id == "b" and [r.activity_id for r in got.skipped] == ["a"]


def test_rain_is_active_when_any_minute_in_the_hour_is_above_the_threshold():
    wet = ent("ok", forecast=forecast(NOW, 0.0)[:10] + forecast(NOW + timedelta(minutes=10), 0.5, 50))
    dry = ent("ok", forecast=forecast(NOW, 0.05))
    assert isinstance(select((rain(),), Ha(sensor__rain=wet), NOW), Selected)
    assert select((rain(),), Ha(sensor__rain=dry), NOW) == Inactive(())


def test_rain_data_over_15_minutes_old_falls_through_to_the_next_activity():
    stale = ent("ok", forecast=forecast(NOW - timedelta(minutes=16), 2.0))
    fresh = ent("ok", forecast=forecast(NOW - timedelta(minutes=14), 2.0))
    ha = Ha(sensor__rain=stale, sensor__note=ent())
    got = select((rain(), text()), ha, NOW)
    assert got.activity.id == "note" and "old" in got.skipped[0].text
    assert select((rain(), text()), Ha(sensor__rain=fresh, sensor__note=ent()), NOW).activity.id == "rain"


def test_rain_with_the_forecast_attribute_missing_or_malformed_is_inactive_with_a_reason():
    for attrs in ({}, {"forecast": "nope"}, {"forecast": [{"datetime": "soon"}]}, {"forecast": []}):
        got = select((rain(),), Ha(sensor__rain=ent("ok", **attrs)), NOW)
        assert isinstance(got, Inactive) and got.reasons[0].activity_id == "rain"


def test_the_rain_attribute_is_the_one_the_template_names():
    ha = Ha(sensor__rain=ent("ok", precip=forecast(NOW, 2.0)))
    assert isinstance(select((rain(attribute="precip"),), ha, NOW), Selected)
    assert isinstance(select((rain(),), ha, NOW), Inactive)


def test_a_score_is_active_only_while_the_game_is_in_progress():
    attrs = dict(team_abbr="HAR", opponent_abbr="SUM", team_score="3", opponent_score="2")
    assert isinstance(select((score(),), Ha(sensor__game=ent("IN", **attrs)), NOW), Selected)
    for state in ("PRE", "POST"):
        assert select((score(),), Ha(sensor__game=ent(state, **attrs)), NOW) == Inactive(())


def test_a_score_missing_a_required_attribute_is_inactive_with_a_reason():
    got = select((score(),), Ha(sensor__game=ent("IN", team_abbr="HAR")), NOW)
    assert isinstance(got, Inactive) and "opponent_abbr" in got.reasons[0].text


def test_an_explicit_condition_replaces_the_default_one():
    a = Activity(id="game", name="game", enabled=True, entity="sensor.game", template={"type": "score"},
                 active_when={"type": "ha_state", "entity_id": "sensor.game", "match": {"equals": "PRE"},
                              "hold_after_min": 5, "max_min": None})
    attrs = dict(team_abbr="HAR", opponent_abbr="SUM", team_score="0", opponent_score="0")
    assert isinstance(select((a,), Ha(sensor__game=ent("PRE", **attrs)), NOW), Selected)


def test_the_reason_log_speaks_once_per_change(caplog):
    log, ha = ReasonLog(), Ha(sensor__note=ent("unavailable"))
    caplog.set_level(logging.INFO)
    for _ in range(3):
        log.observe(select((text(),), ha, NOW))
    assert len(caplog.records) == 1
    ha.data["sensor.note"] = ent("unknown")
    log.observe(select((text(),), ha, NOW))
    assert len(caplog.records) == 2
    ha.data["sensor.note"] = ent()
    log.observe(select((text(),), ha, NOW))
    ha.data["sensor.note"] = ent("unknown")
    log.observe(select((text(),), ha, NOW))
    assert len(caplog.records) == 3  # it recovered in between, so this is a new change


def test_a_stale_rain_reason_is_logged_once_however_many_minutes_pass(caplog):
    log = ReasonLog()
    caplog.set_level(logging.INFO)
    stale = Ha(sensor__rain=ent("ok", forecast=forecast(NOW - timedelta(minutes=20), 2.0)))
    for minutes in range(0, 6):
        log.observe(select((rain(),), stale, NOW + timedelta(minutes=minutes)))
    assert len(caplog.records) == 1


def test_the_later_active_entries_follow_the_first_in_list_order():
    ha = Ha(sensor__a=ent(), sensor__b=ent("off"), sensor__c=ent(), sensor__d=ent())
    acts = (text("a", "sensor.a"), text("b", "sensor.b", when=("sensor.b", "on")), text("c", "sensor.c"),
            text("d", "sensor.d"))
    got = select(acts, ha, NOW)
    assert got.activity.id == "a"
    assert [(e.activity.id, e.entity) for e in got.rest] == [("c", ent()), ("d", ent())]


def test_one_active_entry_has_no_rest():
    got = select((text("a", "sensor.a"),), Ha(sensor__a=ent()), NOW)
    assert got.rest == ()


def test_an_unusable_entry_after_the_first_active_one_still_gets_a_reason():
    ha = Ha(sensor__a=ent(), sensor__b=ent("unavailable"), sensor__c=ent())
    got = select((text("a", "sensor.a"), text("b", "sensor.b"), text("c", "sensor.c")), ha, NOW)
    assert [r.activity_id for r in got.skipped] == ["b"]
    assert [e.activity.id for e in got.rest] == ["c"]


def test_a_disabled_entry_after_the_first_active_one_stays_silent_and_out_of_the_rest():
    ha = Ha(sensor__a=ent(), sensor__b=ent())
    got = select((text("a", "sensor.a"), text("b", "sensor.b", enabled=False)), ha, NOW)
    assert got.skipped == () and got.rest == ()


def test_the_reason_log_speaks_for_an_entry_after_the_one_shown(caplog):
    log, ha = ReasonLog(), Ha(sensor__a=ent(), sensor__b=ent("unavailable"))
    caplog.set_level(logging.INFO)
    log.observe(select((text("a", "sensor.a"), text("b", "sensor.b")), ha, NOW))
    assert [r.getMessage() for r in caplog.records] == ["activity b is not shown: sensor.b is unavailable"]


def test_reason_log_logs_each_change_once_across_threads() -> None:
    import threading

    from tests.fakes import SignallingLock, race

    a_inside, release_a, progress = threading.Event(), threading.Event(), threading.Event()
    lines: list[str] = []

    class Logger:
        def info(self, msg: str, *args: object) -> None:
            lines.append(msg % args)
            if threading.current_thread().name == "A":
                a_inside.set()
                release_a.wait(5.0)

    log, ha = ReasonLog(Logger(), lock=SignallingLock(progress)), Ha(sensor__note=ent("unavailable"))
    result = select((text(),), ha, NOW)
    race(lambda: log.observe(result), lambda: log.observe(result), a_inside, release_a, progress)
    assert len(lines) == 1
