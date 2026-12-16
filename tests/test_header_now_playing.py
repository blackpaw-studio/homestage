"""The now_playing activity: when it shows (the probe), then how it draws."""

from __future__ import annotations

from datetime import datetime, timezone
from types import MappingProxyType

import pytest

from director.activities.model import Activity
from director.activities.select import Inactive, Selected, select
from director.ha import EntityData

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
ENTITY = "now_playing.atv_living_room"


def player(state="playing", **attributes) -> EntityData:
    return EntityData(state, MappingProxyType({"title": "Blue in Green", **attributes}))


def activity(when: str | None = None) -> Activity:
    condition = None if when is None else {"type": "ha_state", "entity_id": ENTITY, "match": {"equals": when},
                                           "hold_after_min": 5, "max_min": None}
    return Activity(id="np", name="Now playing", enabled=True, entity=ENTITY, template={"type": "now_playing"},
                    active_when=condition)


class Ha:
    def __init__(self, data: EntityData | None) -> None:
        self.data = data

    def entity(self, entity_id):
        return self.data if entity_id == ENTITY else None


def shown(entity: EntityData | None, a: Activity | None = None) -> bool:
    return isinstance(select((a or activity(),), Ha(entity), NOW), Selected)


@pytest.mark.parametrize("state", ["playing", "paused"])
def test_it_shows_while_the_player_plays_or_is_paused(state):
    assert shown(player(state))


@pytest.mark.parametrize("state", ["stopped", "idle", "disconnected"])
def test_it_is_hidden_when_stopped_idle_or_disconnected(state):
    assert not shown(player(state))


def test_an_unknown_player_is_skipped_with_a_reason():
    got = select((activity(),), Ha(None), NOW)
    assert isinstance(got, Inactive) and "not available" in got.reasons[0].text


@pytest.mark.parametrize("title", [None, "", "   "])
def test_with_nothing_to_name_there_is_nothing_to_draw_whatever_the_condition_says(title):
    assert not shown(player("playing", title=title))
    assert not shown(player("playing", title=title), activity(when="playing"))


def test_a_custom_condition_replaces_the_default():
    assert not shown(player("paused"), activity(when="playing"))  # the condition decides, not the default
    assert shown(player("playing"), activity(when="playing"))
