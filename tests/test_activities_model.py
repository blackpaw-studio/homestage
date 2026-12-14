"""Activities in settings: the model, its wire shape, validation, and what it subscribes."""

import pytest

from tests.test_settings import HA as HA_TRIGGER
from tests.test_settings import check, errors, raw

GARAGE = {"id": None, "name": "Garage door", "enabled": True, "entity": "cover.garage",
          "template": {"type": "text", "title": "Garage door open", "subtitle": "since_change", "symbol": "garage"},
          "active_when": {"type": "ha_state", "entity_id": "cover.garage", "match": {"equals": "open"},
                          "hold_after_min": 5, "max_min": None}}
RAIN = {"id": None, "name": "Rain", "enabled": True, "entity": "sensor.rain_next_hour",
        "template": {"type": "rain", "attribute": "forecast"}, "active_when": None}
SCORE = {"id": None, "name": "Game", "enabled": False, "entity": "sensor.team_tracker",
         "template": {"type": "score", "note_attribute": None}, "active_when": None}


def with_activities(*items, **extra) -> dict:
    return raw(activities=list(items), **extra)


def test_a_settings_body_without_activities_loads_with_none_and_serialises_unchanged():
    from director.settings import to_dict, to_file_dict

    s = check(raw())
    assert s.activities == ()
    assert "activities" not in to_dict(s) and "activities" not in to_file_dict(s)


def test_activities_round_trip_in_order_with_ids_assigned_from_names():
    from director.settings import to_dict, to_file_dict

    s = check(with_activities(GARAGE, RAIN, SCORE))
    assert [a.id for a in s.activities] == ["garage-door", "rain", "game"]
    assert [a.template.type for a in s.activities] == ["text", "rain", "score"]
    again = check(to_file_dict(s), current=None)
    assert again.activities == s.activities
    assert to_dict(s)["activities"][0]["template"]["symbol"] == "garage"


def test_an_absent_activities_field_keeps_the_stored_list_and_an_empty_one_clears_it():
    cur = check(with_activities(GARAGE))
    assert check(raw(), current=cur).activities == cur.activities
    assert check(raw(activities=[]), current=cur).activities == ()


def test_a_saved_id_survives_a_rename_and_an_unknown_id_is_refused():
    cur = check(with_activities(GARAGE))
    renamed = {**GARAGE, "id": "garage-door", "name": "Garage"}
    assert check(raw(activities=[renamed]), current=cur).activities[0].id == "garage-door"
    assert errors(raw(activities=[{**GARAGE, "id": "nope"}]), current=cur)["activities.0.id"].startswith("unknown id")


def test_duplicate_ids_are_rejected():
    cur = check(with_activities(GARAGE, RAIN))
    dup = [{**GARAGE, "id": "garage-door"}, {**RAIN, "id": "garage-door"}]
    assert errors(raw(activities=dup), current=cur)["activities.1.id"] == "duplicate id"


def test_an_unknown_template_is_rejected_at_its_path():
    bad = {**GARAGE, "template": {"type": "sparkles"}}
    assert any(path.startswith("activities.0.template") for path in errors(raw(activities=[bad])))


def test_template_options_belong_to_their_template():
    bad = {**RAIN, "template": {"type": "rain", "title": "x"}}
    assert errors(raw(activities=[bad]))


def test_an_active_when_with_hold_fields_is_rejected():
    held = {**GARAGE, "active_when": {**GARAGE["active_when"], "hold_after_min": 30}}
    assert "activities.0.active_when" in errors(raw(activities=[held]))
    capped = {**GARAGE, "active_when": {**GARAGE["active_when"], "max_min": 10}}
    assert "activities.0.active_when" in errors(raw(activities=[capped]))


def test_the_text_subtitle_is_the_state_an_attribute_or_the_time_since_the_change():
    for good in ("state", "since_change", "attribute:next_service"):
        ok = {**GARAGE, "template": {**GARAGE["template"], "subtitle": good}}
        assert check(raw(activities=[ok])).activities[0].template.subtitle == good
    bad = {**GARAGE, "template": {**GARAGE["template"], "subtitle": "attribute:Bad Name"}}
    assert errors(raw(activities=[bad]))


def test_activity_entities_and_their_conditions_are_subscribed():
    s = check(with_activities(GARAGE, {**RAIN, "active_when": {**HA_TRIGGER, "entity_id": "binary_sensor.wet"}}))
    assert {"cover.garage", "sensor.rain_next_hour", "binary_sensor.wet"} <= s.ha_entities()


def test_there_is_a_ceiling_on_the_number_of_activities():
    from director.settings import MAX_ACTIVITIES

    many = [{**RAIN, "name": f"Rain {i}"} for i in range(MAX_ACTIVITIES + 1)]
    assert "activities" in errors(raw(activities=many))


ALERT = {"id": None, "name": "Weather alerts", "enabled": True, "entity": "nws.alerts",
         "template": {"type": "alert"}, "active_when": None}


def test_an_alert_template_defaults_to_a_moderate_floor_and_round_trips():
    from director.settings import to_dict, to_file_dict

    s = check(with_activities(ALERT))
    assert s.activities[0].template.min_severity == "Moderate"
    assert to_dict(s)["activities"][0]["template"] == {"type": "alert", "min_severity": "Moderate"}
    assert check(to_file_dict(s), current=None).activities == s.activities


def test_an_alert_floor_must_be_a_known_severity():
    bad = {**ALERT, "template": {"type": "alert", "min_severity": "Catastrophic"}}
    assert errors(raw(activities=[bad]))
    ok = {**ALERT, "template": {"type": "alert", "min_severity": "Severe"}}
    assert check(raw(activities=[ok])).activities[0].template.min_severity == "Severe"


def test_an_alert_activity_must_read_the_nws_entity():
    bad = {**ALERT, "entity": "sensor.x"}
    assert errors(raw(activities=[bad]))
    # Other templates may still read it.
    assert check(raw(activities=[{**GARAGE, "entity": "nws.alerts"}])).activities[0].entity == "nws.alerts"


def test_the_virtual_nws_entity_is_never_subscribed_from_home_assistant():
    s = check(with_activities(ALERT, RAIN))
    assert "nws.alerts" not in s.ha_entities()
    assert "sensor.rain_next_hour" in s.ha_entities()
