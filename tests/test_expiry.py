"""expiry_instant: when a trigger's `expires` says it ends, read live from the timestamp entity."""

from datetime import datetime, timedelta, timezone

import pytest

from director.expiry import expiry_instant
from director.ha import EntityData
from director.rules import HaStateTrigger, SunTrigger

UTC = timezone.utc
ETA = datetime(2026, 6, 21, 20, 0, tzinfo=UTC)


def trigger(expires="default", **kw) -> HaStateTrigger:
    exp = {"entity": "sensor.order_eta", "attribute": "eta", "after_min": 5} if expires == "default" else expires
    return HaStateTrigger.model_validate({"type": "ha_state", "entity_id": "sensor.order", "match": {"equals": "on"},
                                          "expires": exp, **kw})


def lookup(entity: EntityData | None):
    return lambda entity_id: entity if entity_id == "sensor.order_eta" else None


def attr(value) -> EntityData:
    return EntityData("on", {"eta": value})


def test_it_is_the_attribute_instant_plus_the_minutes():
    assert expiry_instant(trigger(), lookup(attr(ETA.isoformat()))) == ETA + timedelta(minutes=5)


def test_a_state_timestamp_is_read_when_no_attribute_is_named():
    entity = EntityData(ETA.isoformat(), {"device_class": "timestamp"})
    exp = {"entity": "sensor.order_eta", "attribute": None, "after_min": 0}
    assert expiry_instant(trigger(exp), lookup(entity)) == ETA


def test_an_offset_eta_is_returned_in_utc():
    eta = ETA.astimezone(timezone(timedelta(hours=-5)))
    got = expiry_instant(trigger(), lookup(attr(eta.isoformat())))
    assert got == ETA + timedelta(minutes=5) and got.utcoffset() == timedelta(0)


@pytest.mark.parametrize("value", [None, "unavailable", "unknown", "", "soon", "2026-06-21T20:00:00", 17, ["x"]])
def test_a_missing_or_unparseable_eta_never_expires(value):
    assert expiry_instant(trigger(), lookup(attr(value))) is None


def test_an_unknown_entity_never_expires():
    assert expiry_instant(trigger(), lookup(None)) is None


def test_a_trigger_without_expires_never_expires():
    assert expiry_instant(trigger(None), lookup(attr(ETA.isoformat()))) is None
    sun = SunTrigger.model_validate({"type": "sun", "event": "sunset", "start_offset_min": 0, "end_offset_min": 5})
    assert expiry_instant(sun, lookup(attr(ETA.isoformat()))) is None
