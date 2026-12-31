"""A saved New Year card: its settings, their shape on disk, and what they ask of Home Assistant."""

from __future__ import annotations

import pytest

from director.card.event_spec import event_spec
from director.rules import Card, card_to_dict
from director.settings import SettingsInvalid
from tests.test_settings import card_source, check, raw, source

ENTITY = "input_boolean.new_year_celebration"


def new_year(**event) -> dict:
    return {"title": "New Year", "layout": "event", "event": {"type": "new_year", **event}}


@pytest.mark.parametrize(("entity", "delay"), [(ENTITY, 7), (None, 0), (ENTITY, 30), (ENTITY, 4.5)])
def test_a_new_year_card_is_saved_as_its_entity_and_delay_alone(entity, delay) -> None:
    saved = card_to_dict(Card.model_validate(new_year(entity=entity, playback_delay_s=delay)))
    assert saved["event"] == {"type": "new_year", "entity": entity, "playback_delay_s": delay}
    assert card_to_dict(Card.model_validate(saved)) == saved


def test_the_entity_is_optional_and_the_delay_five_seconds() -> None:
    spec = event_spec(Card.model_validate(new_year()))
    assert (spec.kind, spec.name, spec.entity, spec.playback_delay_s) == ("new_year", "", None, 5)


@pytest.mark.parametrize(("field", "value"), [
    ("name", "Robin"), ("age", 7), ("player", {"entity_id": "media_player.den"}), ("messages", ["Hello"]),
    ("playback_delay_s", -1), ("playback_delay_s", 31), ("playback_delay_s", True), ("playback_delay_s", "5"),
    ("playback_delay_s", float("nan")), ("playback_delay_s", None), ("entity", "not an entity"),
])
def test_a_new_year_card_refuses_what_it_cannot_show(field: str, value: object) -> None:
    with pytest.raises(SettingsInvalid) as caught:
        check(raw(sources=[source("camera"), card_source(card=new_year(**{field: value}))]))
    assert any(path.startswith(f"sources.1.card.event.{field}") for path in caught.value.fields)


@pytest.mark.parametrize(("field", "value"), [("entity", ENTITY), ("playback_delay_s", 9)])
def test_a_birthday_refuses_the_new_year_settings(field: str, value: object) -> None:
    card = {"title": "Party", "layout": "event", "event": {"type": "birthday", "name": "Robin", field: value}}
    with pytest.raises(SettingsInvalid) as caught:
        check(raw(sources=[source("camera"), card_source(card=card)]))
    assert f"sources.1.card.event.{field}" in caught.value.fields


@pytest.mark.parametrize("event", [{"type": "birthday"}, {"type": "birthday", "name": "  "}])
def test_a_birthday_still_needs_a_name(event: dict) -> None:
    card = {"title": "Party", "layout": "event", "event": event}
    with pytest.raises(SettingsInvalid) as caught:
        check(raw(sources=[source("camera"), card_source(card=card)]))
    assert "sources.1.card.event.name" in caught.value.fields


def test_a_birthday_is_saved_as_before() -> None:
    card = {"title": "Party", "layout": "event", "event": {"type": "birthday", "name": "Robin", "age": 7}}
    assert card_to_dict(Card.model_validate(card))["event"] == {"type": "birthday", "name": "Robin", "age": 7}


def test_the_entity_is_followed_from_home_assistant() -> None:
    card = card_source(card=new_year(entity=ENTITY))
    assert ENTITY in check(raw(sources=[source("camera"), card])).ha_entities()


def test_a_card_without_an_entity_reads_none() -> None:
    plain = check(raw(sources=[source("camera"), card_source(card=new_year())]))
    assert plain.ha_entities() == check(raw(sources=[source("camera")])).ha_entities()
