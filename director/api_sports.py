"""The sports API, for the activity editor's Team dropdown.

    GET /api/sports/teams?league=<l>   [{id, abbr, name, logo}] sorted by name; 400 for an unknown league, 502 when
                                       ESPN can't be reached and nothing is cached

Served from the director's own cache (24 h); the browser never calls ESPN. It rides the same app as /api/settings,
so the same Host and Origin guard applies.
"""

from __future__ import annotations

from aiohttp import web

from director.sports.ids import LEAGUES
from director.sports.teams import TeamsDirectory, TeamsUnavailable


def install_sports(app: web.Application, directory: TeamsDirectory) -> None:
    """Add the route. Call before install_v2 (its catch-all GET must stay last)."""

    async def teams(request: web.Request) -> web.Response:
        league = request.query.get("league", "")
        if league not in LEAGUES:
            return web.json_response({"error": "unknown_league", "leagues": list(LEAGUES)}, status=400)
        try:
            found = await directory.teams(league)
        except TeamsUnavailable:
            return web.json_response({"error": "teams_failed"}, status=502)
        return web.json_response([{"id": t.id, "abbr": t.abbr, "name": t.name, "logo": t.logo} for t in found])

    app.router.add_get("/api/sports/teams", teams)
