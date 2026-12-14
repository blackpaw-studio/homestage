"""NWS alerts: the GeoJSON reply reduced to the normalized alert list, and the request point."""

import json
from pathlib import Path

import pytest

from director.nws.parse import NwsParseError, parse_alerts, point

FIXTURES = Path(__file__).parent / "fixtures" / "nws"


def reply(name: str = "alerts_mixed.json") -> bytes:
    return (FIXTURES / name).read_bytes()


def by_id(alerts) -> dict:
    return {a["id"]: a for a in alerts}


def test_a_mixed_reply_keeps_the_actual_non_cancel_alerts_in_order_and_drops_the_rest():
    alerts = parse_alerts(reply())
    assert [a["id"] for a in alerts] == ["urn:test:wind", "urn:test:storm", "urn:test:fog", "urn:test:later",
                                         "urn:test:dire"]


def test_an_alert_is_normalised_to_the_seven_fields():
    wind = by_id(parse_alerts(reply()))["urn:test:wind"]
    assert wind == {"id": "urn:test:wind", "event": "Wind Advisory", "severity": "Moderate",
                    "headline": "Wind Advisory issued", "onset": "2026-12-14T10:00:00-08:00",
                    "ends": "2026-12-14T20:00:00-08:00", "sent": "2026-12-14T08:00:00-08:00"}


def test_cancel_messages_and_test_status_alerts_are_dropped():
    ids = {a["id"] for a in parse_alerts(reply())}
    assert "urn:test:cancel" not in ids and "urn:test:drill" not in ids


def test_no_end_falls_back_to_expires_and_a_missing_onset_stays_none():
    alerts = by_id(parse_alerts(reply()))
    assert alerts["urn:test:fog"]["ends"] == "2026-12-14T11:00:00-08:00"
    assert alerts["urn:test:later"]["onset"] is None


def test_an_unknown_severity_string_becomes_unknown():
    assert by_id(parse_alerts(reply()))["urn:test:dire"]["severity"] == "Unknown"


def test_features_missing_an_id_or_an_event_are_dropped():
    assert all(a["event"] and a["id"] for a in parse_alerts(reply()))
    assert len(parse_alerts(reply())) == 5


def test_no_features_is_an_empty_list():
    assert parse_alerts(reply("alerts_none.json")) == ()


@pytest.mark.parametrize("body", [b"not json", b"[]", b"{}", b'{"features": "x"}', b'{"features": [1]}'])
def test_a_body_that_is_not_an_alert_collection_raises(body):
    with pytest.raises(NwsParseError):
        parse_alerts(body)


def test_a_point_is_rounded_to_four_decimals_without_trailing_zeros():
    assert point(41.0, -122.40001) == "41,-122.4"
    assert point(41.123456, -122.987654) == "41.1235,-122.9877"


def test_an_oversized_event_or_headline_is_capped_so_a_hostile_body_cannot_stall_the_header():
    from director.nws.parse import MAX_TEXT_CHARS

    body = json.dumps({"features": [{"properties": {
        "id": "urn:test:long", "event": "E" * 5000, "headline": "H" * 5000, "severity": "Minor",
        "status": "Actual", "messageType": "Alert"}}]}).encode()
    [alert] = parse_alerts(body)
    assert len(alert["event"]) <= MAX_TEXT_CHARS and len(alert["headline"]) <= MAX_TEXT_CHARS
    assert alert["event"].startswith("EEE")
