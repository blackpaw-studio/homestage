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


def test_an_active_when_with_an_expiry_is_rejected():
    expiring = {**GARAGE, "active_when": {**GARAGE["active_when"],
                                          "expires": {"entity": "sensor.eta", "attribute": None, "after_min": 5}}}
    assert "activities.0.active_when" in errors(raw(activities=[expiring]))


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


# ---- the built-in sports source (sports.<league>_<ESPN team id>) --------------------------------------------------

KNICKS = {**SCORE, "name": "Knicks", "enabled": True, "entity": "sports.nba_18"}


def test_a_built_in_team_on_the_score_template_saves_and_is_never_asked_of_home_assistant():
    s = check(with_activities(KNICKS, RAIN))
    assert s.activities[0].entity == "sports.nba_18"
    assert "sports.nba_18" not in s.ha_entities() and "sensor.rain_next_hour" in s.ha_entities()


@pytest.mark.parametrize("league", ["nba", "nfl", "mlb", "nhl", "wnba"])
def test_every_supported_league_is_a_valid_team_source(league):
    assert check(with_activities({**KNICKS, "entity": f"sports.{league}_30"}))


@pytest.mark.parametrize("entity", ["sports.nba_0", "sports.nba_abc", "sports.nba_", "sports.soccer_18",
                                    "sports.ncaaf_18", "sports.nba_1234567", "sports.nba", "sports.nba_01"])
def test_a_team_that_is_not_a_league_and_a_positive_id_is_refused_with_the_form(entity):
    got = errors(with_activities({**KNICKS, "entity": entity}))
    assert any("sports.<nba|nfl|mlb|nhl|wnba>_<ESPN team id>" in message for message in got.values()), got


def test_a_built_in_team_needs_the_score_template():
    got = errors(with_activities({**GARAGE, "entity": "sports.nba_18"}))
    assert any("built-in scores need the score template" in message for message in got.values()), got
    assert errors(with_activities({**RAIN, "entity": "sports.nba_18"}))


def test_a_condition_on_a_built_in_team_needs_a_valid_id_too():
    ok = {**GARAGE, "active_when": {**HA_TRIGGER, "entity_id": "sports.nba_18"}}
    assert check(with_activities(ok)).activities[0].active_when.entity_id == "sports.nba_18"
    bad = {**GARAGE, "active_when": {**HA_TRIGGER, "entity_id": "sports.nba_x"}}
    assert errors(with_activities(bad))


def test_an_ha_state_rule_on_a_built_in_team_points_to_the_sports_trigger():
    from tests.test_settings import rule

    got = errors(raw(rules=[rule("golden-hour", trigger={**HA_TRIGGER, "entity_id": "sports.nba_18"})]))
    assert any("Team game is live" in message for message in got.values()), got


def test_a_sports_rule_trigger_with_a_bad_team_errors_at_its_path():
    from tests.test_settings import rule

    got = errors(raw(rules=[rule("golden-hour", trigger={"type": "sports", "team": "sports.xfl_1"})]))
    assert "rules.0.trigger.team" in got, got


# ---- the built-in now playing source (now_playing.atv_<slug>, now_playing.ha_<player>) ---------------------------

NP_ACTIVITY = {"id": None, "name": "Now playing", "enabled": True, "entity": "now_playing.atv_living_room",
               "template": {"type": "now_playing"}, "active_when": None}


def test_a_now_playing_activity_round_trips_and_is_never_subscribed_from_home_assistant():
    from director.settings import to_dict, to_file_dict

    s = check(with_activities(NP_ACTIVITY))
    assert s.activities[0].template.type == "now_playing"
    assert to_dict(s)["activities"][0]["template"] == {"type": "now_playing"}
    assert check(to_file_dict(s), current=None).activities == s.activities
    assert "now_playing.atv_living_room" not in s.ha_entities()


@pytest.mark.parametrize("entity", ["now_playing.ha_kitchen_sonos", "now_playing.atv_2"])
def test_a_now_playing_activity_may_read_either_kind_of_player(entity):
    assert check(with_activities({**NP_ACTIVITY, "entity": entity})).activities[0].entity == entity


@pytest.mark.parametrize("entity", ["sensor.music", "now_playing.living_room", "now_playing.atv_"])
def test_a_now_playing_activity_must_read_a_built_in_player(entity):
    got = errors(with_activities({**NP_ACTIVITY, "entity": entity}))
    assert any("now_playing.atv_" in message for message in got.values()), got


def test_only_the_now_playing_template_reads_the_now_playing_domain():
    got = errors(with_activities({**GARAGE, "entity": "now_playing.atv_living_room"}))
    assert any("now_playing" in message for message in got.values()), got


def test_an_ha_state_condition_on_a_now_playing_player_may_name_a_built_in_player_only():
    ok = {**NP_ACTIVITY, "active_when": {**HA_TRIGGER, "entity_id": "now_playing.atv_living_room"}}
    assert check(with_activities(ok)).activities[0].active_when.entity_id == "now_playing.atv_living_room"
    bad = {**NP_ACTIVITY, "active_when": {**HA_TRIGGER, "entity_id": "now_playing.nope"}}
    assert errors(with_activities(bad))


def test_a_now_playing_activity_on_an_ha_player_makes_the_director_track_that_player():
    ha_player = {**NP_ACTIVITY, "entity": "now_playing.ha_kitchen_sonos"}
    s = check(with_activities(ha_player))
    assert "media_player.kitchen_sonos" in s.ha_players()
    assert "media_player.kitchen_sonos" in s.ha_entities()  # so HA's own state for the player is subscribed too
    assert check(with_activities(NP_ACTIVITY)).ha_players() == frozenset()  # an Apple TV is no HA player
