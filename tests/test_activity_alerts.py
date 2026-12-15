"""Alert activities: which alerts qualify, which one is on top, and the probe's verdicts on the entity data."""

from datetime import datetime, timedelta, timezone
from types import MappingProxyType

from director.activities.alerts import alert_list, has_qualifying, qualifying, top
from director.activities.model import Activity
from director.activities.probe import Invalid, Valid, probe
from director.activities.select import Inactive, Selected, select
from director.ha import EntityData

NOW = datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def wire(event="Wind Advisory", severity="Moderate", onset=NOW - HOUR, ends=NOW + HOUR, id="a1", **extra) -> dict:
    iso = lambda t: None if t is None else t.isoformat()
    return {"id": id, "event": event, "severity": severity, "headline": f"{event} issued", "onset": iso(onset),
            "ends": iso(ends), "sent": iso(NOW - 2 * HOUR), **extra}


def ent(*alerts, **attributes) -> EntityData:
    attrs = {"alerts": list(alerts), **attributes}
    return EntityData(str(len(alerts)), MappingProxyType(attrs))


def alert_activity(floor="Moderate", id="weather-alerts") -> Activity:
    return Activity(id=id, name=id, enabled=True, entity="nws.alerts",
                    template={"type": "alert", "min_severity": floor})


class Ha:
    def __init__(self, data: EntityData | None) -> None:
        self.data = data

    def entity(self, entity_id):
        return self.data


def parsed(*alerts):
    return alert_list({"alerts": list(alerts)})


def test_alerts_below_the_floor_or_already_ended_do_not_qualify():
    alerts = parsed(wire(id="a", severity="Severe"), wire(id="b", severity="Minor"),
                    wire(id="c", severity="Extreme", ends=NOW - timedelta(minutes=1)), wire(id="d", ends=None))
    assert [a.id for a in qualifying(alerts, "Moderate", NOW)] == ["a", "d"]
    assert [a.id for a in qualifying(alerts, "Unknown", NOW)] == ["a", "b", "d"]
    assert [a.id for a in qualifying(alerts, "Extreme", NOW)] == []


def test_the_top_alert_is_the_most_severe_then_the_latest_onset_with_no_onset_last():
    alerts = parsed(wire(id="mod", severity="Moderate"),
                    wire(id="sev-early", severity="Severe", onset=NOW - 3 * HOUR),
                    wire(id="sev-late", severity="Severe", onset=NOW - HOUR),
                    wire(id="sev-none", severity="Severe", onset=None))
    assert top(alerts).id == "sev-late"
    assert top(alerts[:1]).id == "mod"
    assert top(parsed(wire(id="x", onset=None), wire(id="y", onset=NOW))).id == "y"
    assert top(()) is None


def test_an_unrecognised_severity_string_ranks_as_unknown():
    assert parsed(wire(severity="Dire"))[0].severity == "Unknown"


def test_the_probe_is_active_when_an_alert_qualifies_and_not_otherwise():
    assert probe(alert_activity(), ent(wire()), NOW) == Valid(True)
    assert probe(alert_activity(), ent(), NOW) == Valid(False, drawable=False)
    assert probe(alert_activity(), ent(wire(severity="Minor")), NOW) == Valid(False, drawable=False)
    assert probe(alert_activity("Minor"), ent(wire(severity="Minor")), NOW) == Valid(True)
    assert probe(alert_activity(), ent(wire(ends=NOW - HOUR)), NOW) == Valid(False, drawable=False)


def test_a_missing_alerts_attribute_is_invalid():
    got = probe(alert_activity(), EntityData("0", MappingProxyType({})), NOW)
    assert got == Invalid("alert data missing: no 'alerts' attribute")


def test_malformed_alert_data_is_invalid_with_a_reason_that_does_not_change_with_time():
    bad = ({"alerts": "nope"}, {"alerts": ["x"]}, {"alerts": [wire(severity=3)]}, {"alerts": [wire(event=None)]},
           {"alerts": [{**wire(), "onset": "yesterday-ish"}]}, {"alerts": [{**wire(), "ends": 12}]})
    for attributes in bad:
        got = probe(alert_activity(), EntityData("1", MappingProxyType(attributes)), NOW)
        assert isinstance(got, Invalid) and got.reason.startswith("alert data malformed"), attributes
        later = probe(alert_activity(), EntityData("1", MappingProxyType(attributes)), NOW + HOUR)
        assert later == got


def test_the_severity_floor_decides_which_activity_wins_the_selection():
    data = Ha(ent(wire(severity="Minor")))
    assert isinstance(select((alert_activity("Minor"),), data, NOW), Selected)
    assert select((alert_activity("Moderate"),), data, NOW) == Inactive(())


def test_an_alert_activity_with_nothing_qualifying_is_skipped_even_when_its_condition_holds():
    when = {"type": "ha_state", "entity_id": "nws.alerts", "match": {"above": 0}, "hold_after_min": 5,
            "max_min": None}
    gated = Activity(id="weather-alerts", name="Weather", enabled=True, entity="nws.alerts",
                     template={"type": "alert", "min_severity": "Moderate"}, active_when=when)
    note = Activity(id="note", name="Note", enabled=True, entity="nws.alerts", template={"type": "text", "title": "T"})
    got = select((gated, note), Ha(ent(wire(severity="Minor"))), NOW)  # one Minor alert: state "1", nothing qualifies
    assert isinstance(got, Selected) and got.activity.id == "note"
    shown = select((gated, note), Ha(ent(wire(severity="Severe"))), NOW)
    assert shown.activity.id == "weather-alerts"


def test_has_qualifying_ranks_severity_against_the_floor_and_drops_ended_alerts():
    attrs = {"alerts": [wire(id="a", severity="Severe"), wire(id="b", severity="Minor"),
                        wire(id="c", severity="Extreme", ends=NOW - timedelta(minutes=1)), wire(id="d", ends=None)]}
    assert has_qualifying(attrs, "Moderate", NOW) is True
    assert has_qualifying(attrs, "Extreme", NOW) is False  # the Extreme one has ended
    assert has_qualifying({"alerts": [wire(severity="Minor")]}, "Moderate", NOW) is False
    assert has_qualifying({"alerts": [wire(ends=None)]}, "Moderate", NOW + 9 * HOUR) is True  # no end stays


def test_an_alert_of_unknown_severity_ranks_below_minor_so_no_rule_floor_reaches_it():
    attrs = {"alerts": [wire(severity="Bogus")]}
    assert alert_list(attrs)[0].severity == "Unknown"
    assert all(has_qualifying(attrs, floor, NOW) is False for floor in ("Moderate", "Severe", "Extreme"))


def test_has_qualifying_is_none_when_the_alerts_are_missing_or_malformed():
    assert has_qualifying({}, "Moderate", NOW) is None
    assert has_qualifying({"alerts": "nope"}, "Moderate", NOW) is None
    assert has_qualifying({"alerts": [wire(), {"event": 3}]}, "Moderate", NOW) is None
    assert has_qualifying({"alerts": []}, "Moderate", NOW) is False
