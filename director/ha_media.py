"""An HA media_player entity, read as a Now Playing event. Pure: no I/O.

`to_event` maps one entity's state and attributes to the same events the Apple TV backend
produces, so everything from `reduce()` on (normalising episodes, wake vs redraw) is shared.
HA down, a missing entity and `unavailable` are `Lost`: the card shows nothing and no rule
matches. A player that plays, buffers or pauses without a title counts as idle.

`artwork_path` is the SSRF guard for artwork: only this player's own proxy path on the HA
host is ever fetched; an absolute URL or any other path gives no art.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from director.app_icons import HA_PLAYER_PREFIX, valid_bundle_id
from director.ha import EntityData
from director.now_playing_state import Event, Lost, Push, Sample

MEDIA_PLAYER = re.compile(r"^media_player\.[a-z0-9_]{1,242}$")  # rules.MediaPlayerId: 255 chars at most
PROXY_PREFIX = "/api/media_player_proxy/"
MAX_TEXT = 512  # longer attribute text is cut; the card shows far less
MAX_NUMBER_DIGITS = 4  # a season or episode number longer than this is not one

_PLAY_STATES = {"playing": "playing", "buffering": "loading", "paused": "paused"}
_UNTITLED_IDLE = frozenset(_PLAY_STATES.values())
_MEDIA_TYPES = {"music": "music", "video": "video", "movie": "video", "tvshow": "video", "episode": "video"}


def to_event(entity_id: str, data: EntityData | None, ha_connected: bool, now: datetime) -> Event:
    """`Lost` unless HA is up and the entity exists and is available; else a `Push` of its sample."""
    if not ha_connected or data is None or data.state == "unavailable":
        return Lost()
    attrs = data.attributes
    return Push(_sample(entity_id, data.state, attrs), _sampled_at(attrs.get("media_position_updated_at"), now))


def app_key(entity_id: str, attrs: Mapping[str, Any]) -> str:
    """The player's `app_id` when it is a bundle id (an iTunes icon lookup), else `ha.<object_id>`."""
    app_id = attrs.get("app_id")
    if valid_bundle_id(app_id):
        return app_id
    return HA_PLAYER_PREFIX + entity_id.split(".", 1)[1]


def app_label(attrs: Mapping[str, Any]) -> str | None:
    """The name shown for the app: `app_name`, else `source`, else the player's `friendly_name`."""
    return next((t for t in (_text(attrs.get(k)) for k in ("app_name", "source", "friendly_name")) if t), None)


def artwork_path(entity_id: str, picture: object) -> str | None:
    """This player's proxy path, without its query, when `picture` is exactly that; else None."""
    if not isinstance(picture, str) or not MEDIA_PLAYER.fullmatch(entity_id) or "\\" in picture:
        return None
    try:
        parts = urlsplit(picture)
    except ValueError:  # a malformed authority (an unclosed "[", say): not our proxy path
        return None
    wanted = PROXY_PREFIX + entity_id
    if parts.scheme or parts.netloc or parts.path != wanted:
        return None
    return wanted


def _sample(entity_id: str, state: str, attrs: Mapping[str, Any]) -> Sample:
    title = _text(attrs.get("media_title"))
    play_state = _PLAY_STATES.get(state, "idle")
    if play_state in _UNTITLED_IDLE and not title:
        play_state = "idle"
    # A player whose art is remotely accessible publishes the remote URL as entity_picture and its
    # proxy path as entity_picture_local; only a proxy path is ever used.
    picture = next((p for p in (attrs.get("entity_picture"), attrs.get("entity_picture_local"))
                    if artwork_path(entity_id, p) is not None), None)
    content_type = attrs.get("media_content_type")
    return Sample(
        play_state=play_state,
        app_id=app_key(entity_id, attrs),
        app_name=app_label(attrs),
        title=title,
        artist=_text(attrs.get("media_artist")),
        album=_text(attrs.get("media_album_name")),
        series=_text(attrs.get("media_series_title")),
        season=_whole(attrs.get("media_season")),
        episode=_whole(attrs.get("media_episode")),
        position=_seconds(attrs.get("media_position")),
        duration=_seconds(attrs.get("media_duration")),
        artwork_id=picture,
        media_type=_MEDIA_TYPES.get(content_type) if isinstance(content_type, str) else None,
    )


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()[:MAX_TEXT]
    return text or None


def _seconds(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number >= 0 else None


def _whole(value: object) -> int | None:
    """A season or episode number: a non-negative int, or a short run of digits."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value < 10 ** MAX_NUMBER_DIGITS else None
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= MAX_NUMBER_DIGITS:
        return int(value)
    return None


def _sampled_at(raw: object, now: datetime) -> datetime:
    """When the position was read: HA's zoned timestamp, else (missing, naive, bad or future) `now`."""
    if not isinstance(raw, str):
        return now
    try:
        at = datetime.fromisoformat(raw)
    except ValueError:
        return now
    if at.tzinfo is None or at > now:
        return now
    return at
