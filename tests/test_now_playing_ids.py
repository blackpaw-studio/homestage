"""The built-in Now Playing entity ids: `now_playing.atv_<slug>` and `now_playing.ha_<media_player object id>`."""

import pytest

from director.now_playing_ids import ha_entity, atv_entity, parse_now_playing_id


def test_an_apple_tv_id_swaps_the_slugs_hyphens_for_underscores():
    assert atv_entity("living-room") == "now_playing.atv_living_room"


def test_a_ha_player_id_drops_the_media_player_domain():
    assert ha_entity("media_player.kitchen_sonos") == "now_playing.ha_kitchen_sonos"


@pytest.mark.parametrize("entity,parsed", [
    ("now_playing.atv_living_room", ("atv", "living_room")),
    ("now_playing.ha_kitchen_sonos", ("ha", "kitchen_sonos")),
    ("now_playing.atv_2", ("atv", "2")),
])
def test_a_valid_id_parses_to_its_kind_and_name(entity, parsed):
    assert parse_now_playing_id(entity) == parsed


@pytest.mark.parametrize("entity", ["now_playing.atv_", "now_playing.ha_", "now_playing.living_room",
                                    "now_playing.ATV_x", "now_playing.atv_a-b", "sensor.atv_x", "now_playing", "",
                                    None, 3])
def test_anything_else_does_not_parse(entity):
    assert parse_now_playing_id(entity) is None
