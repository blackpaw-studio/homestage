"""The HA media player API, for the Now Playing source and rule editors.

    GET /api/ha-players/{entity_id}   a configured player's live state and the apps seen on it

The picker itself reuses `GET /api/ha/entities?domain=media_player`. Only players a saved
source or rule names are answered (404 otherwise), so a client cannot make the director track
arbitrary entities. The body never carries the player's picture URL: it holds an HA token.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Protocol

from aiohttp import web

from director.app_icons import upload_only
from director.ha_media import MEDIA_PLAYER
from director.now_playing_state import NpState


class PlayersLike(Protocol):
    def state(self, entity_id: str) -> NpState | None: ...

    def name(self, entity_id: str) -> str | None: ...

    def apps(self, entity_id: str) -> list[tuple[str, str]] | None: ...


def trigger_apps(seen: Iterable[tuple[str, str]]) -> list[dict[str, str]]:
    """What a rule can match each seen app by: its bundle id when it has one, else its name (unique)."""
    out: dict[str, str] = {}
    for key, name in seen:
        value = name if upload_only(key) else key
        if value:
            out.setdefault(value, name or key)
    return [{"bundle_id": value, "name": name} for value, name in out.items()]


def player_json(entity_id: str, state: NpState, name: str | None, seen: Iterable[tuple[str, str]]) -> dict[str, Any]:
    return {"entity_id": entity_id, "name": name, "status": state.status, "play_state": state.play_state,
            "title": state.title, "artist": state.artist, "app_id": state.app_id, "app_name": state.app_name,
            "apps": trigger_apps(seen)}


def install_ha_players(app: web.Application, players: PlayersLike) -> None:
    """Add the route. Call before install_v2 (its catch-all GET must stay last)."""

    async def get_player(request: web.Request) -> web.Response:
        entity_id = request.match_info["entity_id"]
        if not MEDIA_PLAYER.fullmatch(entity_id):
            return web.json_response({"error": "bad_entity_id"}, status=400)
        state = players.state(entity_id)
        if state is None:
            return web.json_response({"error": "not_found"}, status=404)
        return web.json_response(player_json(entity_id, state, players.name(entity_id), players.apps(entity_id) or ()))

    app.router.add_get("/api/ha-players/{entity_id:.+}", get_player)
