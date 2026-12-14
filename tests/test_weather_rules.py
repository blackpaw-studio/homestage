"""Weather rule matching: each condition reads the same data the activities show; unavailable data never matches."""

from datetime import datetime, timedelta, timezone
from types import MappingProxyType

import pytest

from director.ha import EntityData
from director.rules import WeatherTrigger
from director.activities.model import NWS_ALERTS, WEATHER_RAIN, Activity
from director.rules import Rule
from director.settings import EffectiveSettings
from director.weather_rules import NO_WEATHER, WeatherReaders, wants, weather_matches, weather_status

NOW = datetime(2026, 12, 14, 18, 7, tzinfo=timezone.utc)
FIRST = NOW.replace(minute=0)  # the coarse feed's first bucket
THIS_MINUTE = NOW.replace(second=0)
HOUR = timedelta(hours=1)


def trigger(condition, **fields) -> WeatherTrigger:
    return WeatherTrigger.model_validate({"type": "weather", "condition": condition, **fields})


def alert(severity="Severe", ends=NOW + HOUR) -> dict:
    return {"id": "a", "event": "Flood Warning", "severity": severity, "headline": "h",
            "onset": (NOW - HOUR).isoformat(), "ends": None if ends is None else ends.isoformat(),
            "sent": (NOW - HOUR).isoformat()}


def alerts(*items) -> EntityData:
    return EntityData(str(len(items)), MappingProxyType({"alerts": list(items)}))


def minutely(wet_at: dict[int, float] | None = None, first: datetime = THIS_MINUTE) -> EntityData:
    """An hour of minutely mm/h from `first`, dry except at the given minute offsets from the current minute."""
    wet_at = wet_at or {}
    offset = (THIS_MINUTE - first) // timedelta(minutes=1)
    points = [{"datetime": (first + timedelta(minutes=i)).isoformat(),
               "precipitation": wet_at.get(i - offset, 0.0)} for i in range(60)]
    return EntityData("0", MappingProxyType({"forecast": points}))


def coarse(mm: list[float]) -> EntityData:
    points = [{"datetime": (FIRST + timedelta(minutes=15 * i)).isoformat(), "precipitation": v}
              for i, v in enumerate(mm)]
    return EntityData("0", MappingProxyType({"forecast": points, "resolution_min": 15}))


def readers(alert_data=None, rain_data=None, covered=None) -> WeatherReaders:
    return WeatherReaders(lambda: alert_data, lambda: rain_data, lambda: covered)


# ---- alert ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("floor", "severity", "matches"), [
    ("moderate", "Moderate", True), ("moderate", "Minor", False), ("moderate", "Severe", True),
    ("severe", "Moderate", False), ("severe", "Severe", True), ("severe", "Extreme", True),
    ("extreme", "Severe", False), ("extreme", "Extreme", True),
])
def test_an_alert_matches_at_or_above_the_severity_floor(floor, severity, matches):
    assert weather_matches(trigger("alert", min_severity=floor), readers(alerts(alert(severity))), NOW) is matches


def test_an_alert_rule_defaults_to_the_severe_floor():
    rule = trigger("alert")
    assert weather_matches(rule, readers(alerts(alert("Moderate"))), NOW) is False
    assert weather_matches(rule, readers(alerts(alert("Severe"))), NOW) is True


def test_an_alert_of_unknown_severity_never_matches_because_the_activity_ranks_it_below_minor():
    data = alerts(alert("Bogus"), alert("Unknown"))
    assert not any(weather_matches(trigger("alert", min_severity=f), readers(data), NOW)
                   for f in ("moderate", "severe", "extreme"))


def test_an_expired_alert_does_not_match_and_one_with_no_end_still_does():
    assert weather_matches(trigger("alert"), readers(alerts(alert(ends=NOW - timedelta(minutes=1)))), NOW) is False
    assert weather_matches(trigger("alert"), readers(alerts(alert(ends=None))), NOW) is True
    assert weather_matches(trigger("alert"), readers(alerts(alert(ends=NOW + timedelta(seconds=1)))), NOW) is True


def test_one_qualifying_alert_among_others_is_enough_and_no_alerts_is_no_match():
    assert weather_matches(trigger("alert"), readers(alerts(alert("Minor"), alert("Severe"))), NOW) is True
    assert weather_matches(trigger("alert"), readers(alerts()), NOW) is False


# ---- raining / rain_within -----------------------------------------------------------------------------


def test_raining_uses_the_minutely_threshold_at_the_current_minute():
    now_minute = {0: 0.11}
    assert weather_matches(trigger("raining"), readers(rain_data=minutely(now_minute)), NOW) is True
    assert weather_matches(trigger("raining"), readers(rain_data=minutely({0: 0.1})), NOW) is False
    assert weather_matches(trigger("raining"), readers(rain_data=minutely({1: 5.0})), NOW) is False  # later minute


def test_raining_uses_the_coarse_threshold_for_a_coarse_feed():
    assert weather_matches(trigger("raining"), readers(rain_data=coarse([0.4, 0, 0, 0])), NOW) is True
    assert weather_matches(trigger("raining"), readers(rain_data=coarse([0.39, 0, 0, 0])), NOW) is False


@pytest.mark.parametrize(("within", "wet_minute", "matches"), [
    (5, 4, True), (5, 5, False), (30, 29, True), (30, 30, False), (60, 59, True), (5, 0, True),
])
def test_rain_within_covers_the_next_within_minutes_and_not_the_minute_after(within, wet_minute, matches):
    data = minutely({wet_minute: 1.0})
    assert weather_matches(trigger("rain_within", within_min=within), readers(rain_data=data), NOW) is matches


def test_rain_within_defaults_to_thirty_minutes():
    rule = trigger("rain_within")
    assert weather_matches(rule, readers(rain_data=minutely({29: 1.0})), NOW) is True
    assert weather_matches(rule, readers(rain_data=minutely({30: 1.0})), NOW) is False


def test_rain_within_on_a_coarse_feed_sees_the_wet_bucket_by_its_start():
    # NOW is 18:07; the second bucket starts at 18:15 (minute 8 from the first slot's start).
    assert weather_matches(trigger("rain_within", within_min=15), readers(rain_data=coarse([0, 1.0, 0, 0])), NOW)
    assert not weather_matches(trigger("rain_within", within_min=5), readers(rain_data=coarse([0, 1.0, 0, 0])), NOW)


# ---- unavailable data never matches --------------------------------------------------------------------


@pytest.mark.parametrize("condition", ["alert", "raining", "rain_within"])
def test_no_snapshot_never_matches(condition):
    assert weather_matches(trigger(condition), NO_WEATHER, NOW) is False
    assert weather_matches(trigger(condition), readers(), NOW) is False


def test_stale_short_or_malformed_rain_data_never_matches():
    stale = minutely({0: 9.0}, first=THIS_MINUTE - timedelta(minutes=30))
    short = EntityData("0", MappingProxyType({"forecast": minutely({0: 9.0}).attributes["forecast"][:30]}))
    for data in (stale, short, EntityData("0", MappingProxyType({}))):
        assert weather_matches(trigger("raining"), readers(rain_data=data), NOW) is False
        assert weather_matches(trigger("rain_within", within_min=60), readers(rain_data=data), NOW) is False


def test_malformed_alert_data_never_matches():
    bad = EntityData("0", MappingProxyType({"alerts": "nope"}))
    assert weather_matches(trigger("alert", min_severity="moderate"), readers(bad), NOW) is False
    assert weather_matches(trigger("alert"), readers(EntityData("0", MappingProxyType({}))), NOW) is False


def test_each_condition_reads_only_its_own_source():
    only_alerts, only_rain = readers(alerts(alert("Extreme"))), readers(rain_data=minutely({0: 9.0}))
    assert weather_matches(trigger("raining"), only_alerts, NOW) is False
    assert weather_matches(trigger("alert"), only_rain, NOW) is False


# ---- status for the editor -----------------------------------------------------------------------------


def test_status_says_whether_each_built_in_source_has_data_or_is_out_of_coverage():
    assert weather_status(NO_WEATHER, NOW) == {"alerts": "waiting", "rain": "waiting"}
    assert weather_status(readers(alerts(), minutely(), True), NOW) == {"alerts": "ok", "rain": "ok"}
    assert weather_status(readers(None, None, False), NOW) == {"alerts": "not_covered", "rain": "waiting"}
    assert weather_status(readers(alerts(), None, False), NOW)["alerts"] == "not_covered"  # coverage wins
    stale = minutely(first=THIS_MINUTE - timedelta(minutes=30))
    assert weather_status(readers(None, stale), NOW)["rain"] == "waiting"


# ---- polling demand ------------------------------------------------------------------------------------


def rule(condition, enabled=True) -> Rule:
    return Rule.model_validate({"id": "r", "name": "R", "enabled": enabled, "source_id": "camera",
                                "trigger": {"type": "weather", "condition": condition}})


def activity(entity, enabled=True) -> Activity:
    template = {"type": "alert"} if entity == NWS_ALERTS else {"type": "rain"}
    return Activity(id="a", name="A", enabled=enabled, entity=entity, template=template)


def settings_with(rules=(), activities=()) -> EffectiveSettings:
    return EffectiveSettings(enabled=True, retry=None, sources=(), rules=tuple(rules), activities=tuple(activities))


def test_an_activity_alone_wants_its_source():
    s = settings_with(activities=[activity(NWS_ALERTS)])
    assert (wants(s, NWS_ALERTS), wants(s, WEATHER_RAIN)) == (True, False)


@pytest.mark.parametrize(("condition", "alerts", "rain"), [
    ("alert", True, False), ("raining", False, True), ("rain_within", False, True),
])
def test_an_enabled_weather_rule_alone_wants_the_source_its_condition_reads(condition, alerts, rain):
    s = settings_with(rules=[rule(condition)])
    assert (wants(s, NWS_ALERTS), wants(s, WEATHER_RAIN)) == (alerts, rain)


def test_a_disabled_weather_rule_and_no_rules_or_activities_want_nothing():
    off = settings_with(rules=[rule("alert", enabled=False), rule("raining", enabled=False)])
    assert (wants(off, NWS_ALERTS), wants(off, WEATHER_RAIN)) == (False, False)
    assert wants(settings_with(), NWS_ALERTS) is False


def test_a_disabled_activity_does_not_want_its_source_even_beside_other_demand():
    s = settings_with(rules=[rule("raining")], activities=[activity(NWS_ALERTS, enabled=False)])
    assert (wants(s, NWS_ALERTS), wants(s, WEATHER_RAIN)) == (False, True)
