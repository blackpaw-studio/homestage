"""Place search for the location setting: Open-Meteo's keyless geocoding API, mapped to the places the UI offers.

The request carries the project User-Agent only. Nothing is cached, and nothing from the reply is kept.
"""

from __future__ import annotations

import json
import math
from typing import Any

import aiohttp
from yarl import URL

from director.config import LocationConfig
from director.http_get import USER_AGENT, Get, capped_get

GEOCODE_BASE = "https://geocoding-api.open-meteo.com/v1/search"
MAX_PLACES = 8
MAX_QUERY_CHARS = 100
FETCH_TIMEOUT_S = 8.0
MAX_BODY_BYTES = 512 * 1024

GeocodeFetch = Get


def geocode_url(query: str, base: str = GEOCODE_BASE) -> str:
    """The search URL; the query travels as an encoded parameter, never in the path."""
    return str(URL(base).with_query({"name": query, "count": MAX_PLACES, "language": "en", "format": "json"}))


def http_geocode_fetch(session: aiohttp.ClientSession, version: str,
                       timeout_s: float = FETCH_TIMEOUT_S) -> GeocodeFetch:
    return capped_get(session, {"User-Agent": USER_AGENT.format(version=version), "Accept": "application/json"},
                      MAX_BODY_BYTES, timeout_s)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _number(value: object) -> float | None:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return float(value) if ok else None


def _place(hit: object) -> dict[str, Any] | None:
    if not isinstance(hit, dict):
        return None
    name, lat, lon, tz = _text(hit.get("name")), _number(hit.get("latitude")), _number(hit.get("longitude")), \
        _text(hit.get("timezone"))
    if name is None or lat is None or lon is None or tz is None:
        return None
    try:
        LocationConfig(lat=lat, lon=lon, tz=tz)  # the same bounds and zone check a saved location gets
    except ValueError:
        return None
    return {"name": name, "admin": _text(hit.get("admin1")), "country": _text(hit.get("country")),
            "lat": lat, "lon": lon, "tz": tz}


def parse_places(body: bytes) -> list[dict[str, Any]]:
    """Up to MAX_PLACES usable places; hits with bad bounds or an unknown zone are dropped. ValueError when the
    body is not the shape the API documents."""
    raw = json.loads(body)
    if not isinstance(raw, dict):
        raise ValueError("not an object")
    hits = raw.get("results", [])
    if not isinstance(hits, list):
        raise ValueError("results is not a list")
    places = (_place(hit) for hit in hits)
    return [p for p in places if p is not None][:MAX_PLACES]
