"""The delivery phase: status mapping, distance thresholds, hysteresis."""

from datetime import datetime, timedelta, timezone

import pytest

from director.card.delivery_phase import (
    DOOR_M,
    HYSTERESIS,
    NEARBY_M,
    PHASES,
    countdown_minutes,
    distance_text,
    phase_for,
    rank,
)
from director.card.geo import haversine_m

HOME = (41.0, -122.4)
MAP = {"in_the_works": "preparing", "heading_to_store": "preparing", "picking_up_order": "picking_up",
       "out_for_delivery": "on_the_way",
       "arriving_soon": "nearby", "dropoff_arrived": "at_door"}
NORTH_M_PER_DEG = 111_195.0  # haversine metres per degree of latitude (R = 6371008.8 m)


def north(m: float) -> tuple[float, float]:
    return HOME[0] + m / NORTH_M_PER_DEG, HOME[1]


@pytest.mark.parametrize("status,courier,expected", [
    ("in_the_works", None, "preparing"),
    ("heading_to_store", north(3000), "preparing"),
    ("heading_to_store", north(500), "preparing"),  # waiting at a restaurant near home is not Nearby
    ("out_for_delivery", north(3000), "on_the_way"),
    ("arriving_soon", north(3000), "nearby"),
    ("dropoff_arrived", north(3000), "at_door"),
    ("dropoff_arrived", None, "at_door"),
    ("arriving_soon", None, "nearby"),
    ("out_for_delivery", None, "on_the_way"),
    (None, None, "preparing"),
    ("cancelled", None, "preparing"),
    ("cancelled", north(3000), "on_the_way"),
])
def test_status_mapping_and_courier_presence(status, courier, expected):
    assert phase_for(status, MAP, courier, HOME, None) == expected


@pytest.mark.parametrize("status,metres,expected", [
    ("out_for_delivery", NEARBY_M + 1, "on_the_way"),
    ("out_for_delivery", NEARBY_M - 1, "nearby"),
    ("out_for_delivery", DOOR_M + 1, "nearby"),
    ("out_for_delivery", DOOR_M - 1, "at_door"),
    ("arriving_soon", DOOR_M - 1, "at_door"),
    (None, NEARBY_M - 1, "nearby"),
    (None, DOOR_M - 1, "at_door"),
])
def test_distance_thresholds_promote_once_the_courier_has_the_order(status, metres, expected):
    assert phase_for(status, MAP, north(metres), HOME, None) == expected


@pytest.mark.parametrize("metres", [3000, NEARBY_M - 1, DOOR_M - 1])
def test_picking_up_is_never_promoted_by_distance(metres):
    assert phase_for("picking_up_order", MAP, north(metres), HOME, None) == "picking_up"
    assert phase_for("picking_up_order", MAP, north(metres), HOME, "picking_up") == "picking_up"


def test_phases_run_in_order_and_picking_up_sits_between_preparing_and_on_the_way():
    assert PHASES == ("preparing", "picking_up", "on_the_way", "nearby", "at_door")
    assert rank("preparing") < rank("picking_up") < rank("on_the_way")


def test_hold_on_dropout_keeps_picking_up():
    assert phase_for(None, MAP, None, HOME, "picking_up") == "picking_up"


def test_a_phase_is_left_only_past_its_threshold_times_the_hysteresis():
    s = "out_for_delivery"
    assert phase_for(s, MAP, north(DOOR_M + 20), HOME, "at_door") == "at_door"
    assert phase_for(s, MAP, north(DOOR_M * HYSTERESIS + 1), HOME, "at_door") == "nearby"
    assert phase_for(s, MAP, north(NEARBY_M + 200), HOME, "nearby") == "nearby"
    assert phase_for(s, MAP, north(NEARBY_M * HYSTERESIS + 1), HOME, "nearby") == "on_the_way"


def test_gps_jitter_around_the_door_threshold_does_not_flap():
    phase, seen = None, []
    for metres in (160, 149, 152, 147, 158, 151, 149, 160):
        phase = phase_for("out_for_delivery", MAP, north(metres), HOME, phase)
        seen.append(phase)
    assert seen == ["nearby"] + ["at_door"] * 7


def test_a_missing_home_falls_back_to_the_status():
    assert phase_for("out_for_delivery", MAP, north(10), None, None) == "on_the_way"
    assert phase_for("arriving_soon", MAP, north(10), None, None) == "nearby"


@pytest.mark.parametrize("seconds,minutes", [(36 * 60, 36), (36 * 60 - 1, 36), (35 * 60 + 1, 36), (60, 1),
                                             (1, 1), (0, 0), (-30, 0), (-61, -1)])
def test_countdown_rounds_up_to_whole_minutes(seconds, minutes):
    now = datetime(2026, 12, 5, 19, 10, tzinfo=timezone.utc)
    assert countdown_minutes(now + timedelta(seconds=seconds), now) == minutes


def test_a_missing_eta_has_no_countdown():
    assert countdown_minutes(None, datetime(2026, 12, 5, tzinfo=timezone.utc)) is None


@pytest.mark.parametrize("metres,text", [(900, "0.9 km"), (1240, "1.2 km"), (160, "0.2 km"), (3600, "3.6 km")])
def test_distance_text(metres, text):
    assert distance_text(metres) == text


def test_haversine_matches_a_known_distance():
    assert haversine_m(HOME, north(1000)) == pytest.approx(1000, abs=0.5)
    assert haversine_m(HOME, HOME) == 0


def test_a_transient_dropout_of_status_and_tracker_holds_the_last_phase():
    assert phase_for(None, MAP, None, HOME, "at_door") == "at_door"
    assert phase_for(None, MAP, None, HOME, "nearby") == "nearby"
    assert phase_for(None, MAP, None, HOME, None) == "preparing"  # no history: nothing to hold
