"""The location API, for the Settings page's location section.

    GET /api/ha-home   Home Assistant's configured home: {lat, lon, tz | null}; 404 when HA is not connected or has none
"""

from __future__ import annotations

from aiohttp import web

from director.ha import HaStates


def install_location(app: web.Application, ha: HaStates) -> None:
    """Add the routes. Call before install_v2 (its catch-all GET must stay last)."""

    async def ha_home(_request: web.Request) -> web.Response:
        home = ha.home
        if not ha.connected or home is None:
            return web.json_response({"error": "no_home"}, status=404)
        return web.json_response({"lat": home[0], "lon": home[1], "tz": ha.home_time_zone})

    app.router.add_get("/api/ha-home", ha_home)
