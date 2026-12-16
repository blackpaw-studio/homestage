"""The built-in Now Playing entity ids: `now_playing.atv_<Apple TV id>` and `now_playing.ha_<media player id>`.

An entity id cannot hold a hyphen, so an Apple TV's slug (`living-room`) is written with underscores
(`now_playing.atv_living_room`) and found again by comparing against the known devices. An HA player is its
`media_player.<object_id>` entity with the domain swapped."""

from __future__ import annotations

import re
from typing import Literal

NOW_PLAYING_DOMAIN = "now_playing"
NOW_PLAYING_FORM = "a now playing activity reads now_playing.atv_<Apple TV id> or now_playing.ha_<media player id>"
HA_PLAYER_DOMAIN = "media_player"
Kind = Literal["atv", "ha"]
_ID = re.compile(rf"^{NOW_PLAYING_DOMAIN}\.(atv|ha)_([a-z0-9_]+)\Z")


def parse_now_playing_id(entity_id: object) -> tuple[Kind, str] | None:
    """`(kind, name)` for a valid built-in player id, else None. The name keeps its underscores."""
    match = _ID.match(entity_id) if isinstance(entity_id, str) else None
    return None if match is None else (match.group(1), match.group(2))  # type: ignore[return-value]


def atv_entity(slug: str) -> str:
    return f"{NOW_PLAYING_DOMAIN}.atv_{slug.replace('-', '_')}"


def ha_entity(player: str) -> str:
    """`media_player.kitchen` -> `now_playing.ha_kitchen`."""
    return f"{NOW_PLAYING_DOMAIN}.ha_{player.removeprefix(HA_PLAYER_DOMAIN + '.')}"
