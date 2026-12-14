"""The location API, for the Settings page's location section.

    GET /api/ha-home          Home Assistant's configured home: {lat, lon, tz | null}; 404 when HA is not connected
                              or has none
    GET /api/geocode?q=...    place search via Open-Meteo: {results: [{name, admin, country, lat, lon, tz}]}; the query
                              is at most 100 characters; an upstream failure is a 502 and the UI falls back to the
                              manual fields
"""

from __future__ import annotations

from aiohttp import web

from director.app_icons.fetch import FetchFailed
from director.geocode import MAX_QUERY_CHARS, GeocodeFetch, geocode_url, parse_places
from director.ha import HaStates


def install_location(app: web.Application, ha: HaStates, geocode: GeocodeFetch) -> None:
    """Add the routes. Call before install_v2 (its catch-all GET must stay last)."""

    async def ha_home(_request: web.Request) -> web.Response:
        home = ha.home
        if not ha.connected or home is None:
            return web.json_response({"error": "no_home"}, status=404)
        return web.json_response({"lat": home[0], "lon": home[1], "tz": ha.home_time_zone})

    async def search(request: web.Request) -> web.Response:
        query = request.query.get("q", "").strip()
        if not query:
            return web.json_response({"error": "query_required"}, status=400)
        if len(query) > MAX_QUERY_CHARS:
            return web.json_response({"error": "query_too_long", "max": MAX_QUERY_CHARS}, status=400)
        try:
            reply = await geocode(geocode_url(query))
            if reply.status != 200:
                raise ValueError(f"the search service answered HTTP {reply.status}")
            return web.json_response({"results": parse_places(reply.body)})
        except FetchFailed as exc:
            problem = f"couldn't reach the search service ({exc})"
        except ValueError as exc:
            problem = f"the search service gave an unusable answer ({exc})"
        return web.json_response({"error": "geocode_failed", "message": problem}, status=502)

    app.router.add_get("/api/ha-home", ha_home)
    app.router.add_get("/api/geocode", search)
