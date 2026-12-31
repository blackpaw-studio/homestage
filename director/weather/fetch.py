"""Outbound HTTP for the weather: Open-Meteo (keyless: rain, forecast, air quality) and Pirate Weather (keyed rain).

A GET with a total timeout, no redirects and a small body cap; any status comes back, and transport errors, timeouts
and oversize bodies raise WeatherFetchFailed. Pirate Weather carries its key in the URL path, so the URL is built here
and nowhere else: failures name the status or the exception type, never a URL.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import quote, urlencode

import aiohttp

from director.app_icons.fetch import FetchFailed
from director.http_get import USER_AGENT, Get, capped_get

ACCEPT = "application/json"
OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
PIRATE_WEATHER = "https://api.pirateweather.net/forecast"
OPEN_METEO_AIR = "https://air-quality-api.open-meteo.com/v1/air-quality"
FORECAST_DAYS = 4  # today and the three the briefing card lists
FETCH_TIMEOUT_S = 10.0
MAX_BODY_BYTES = 256 * 1024  # a minutely block is a few KB
COORDINATE_DECIMALS = 4
# One step before the current one, and eight from it: with the 10 minute poll, trimming the buckets that ended
# still leaves more than the hour the contract asks for.
OPEN_METEO_PAST_STEPS, OPEN_METEO_FORECAST_STEPS = 1, 8


@dataclass(frozen=True)
class WeatherReply:
    status: int
    body: bytes


OpenMeteoFetch = Callable[[float, float], Awaitable[WeatherReply]]  # (lat, lon)
PirateFetch = Callable[[str, float, float], Awaitable[WeatherReply]]  # (key, lat, lon)


class WeatherFetchFailed(Exception):
    """The request did not produce a reply. The message never holds the body, a URL or a key."""


def _coordinate(value: float) -> str:
    return f"{value:.{COORDINATE_DECIMALS}f}"


def om_url(lat: float, lon: float) -> str:
    query = urlencode({
        "latitude": _coordinate(lat), "longitude": _coordinate(lon),
        "minutely_15": "precipitation,precipitation_probability",
        "past_minutely_15": OPEN_METEO_PAST_STEPS, "forecast_minutely_15": OPEN_METEO_FORECAST_STEPS,
        "timeformat": "unixtime",
    }, safe=",")
    return f"{OPEN_METEO}?{query}"


def pw_url(key: str, lat: float, lon: float) -> str:
    """Never returned from this module, logged or put in an error: the key is part of the path."""
    return (f"{PIRATE_WEATHER}/{quote(key, safe='')}/{_coordinate(lat)},{_coordinate(lon)}"
            "?exclude=currently,hourly,daily,alerts&units=si")


def forecast_url(lat: float, lon: float) -> str:
    """`timezone=auto` makes the days the place's own, so no zone name is sent."""
    query = urlencode({
        "latitude": _coordinate(lat), "longitude": _coordinate(lon),
        "current": "temperature_2m,weather_code,is_day",
        "hourly": "temperature_2m,precipitation_probability,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,uv_index_max",
        "forecast_days": FORECAST_DAYS, "timeformat": "unixtime", "timezone": "auto",
    }, safe=",")
    return f"{OPEN_METEO}?{query}"


def air_url(lat: float, lon: float) -> str:
    query = urlencode({"latitude": _coordinate(lat), "longitude": _coordinate(lon), "current": "us_aqi"})
    return f"{OPEN_METEO_AIR}?{query}"


def weather_get(session: aiohttp.ClientSession, version: str, timeout_s: float = FETCH_TIMEOUT_S) -> Get:
    """The real GET. The User-Agent names the project, never the person running it."""
    return capped_get(session, {"User-Agent": USER_AGENT.format(version=version), "Accept": ACCEPT},
                      MAX_BODY_BYTES, timeout_s)


async def _reply(get: Get, url: str) -> WeatherReply:
    try:
        reply = await get(url)
    except FetchFailed as exc:
        raise WeatherFetchFailed(str(exc)) from None
    return WeatherReply(reply.status, reply.body)


def open_meteo_fetch(get: Get) -> OpenMeteoFetch:
    async def fetch(lat: float, lon: float) -> WeatherReply:
        return await _reply(get, om_url(lat, lon))

    return fetch


def forecast_fetch(get: Get) -> OpenMeteoFetch:
    async def fetch(lat: float, lon: float) -> WeatherReply:
        return await _reply(get, forecast_url(lat, lon))

    return fetch


def air_fetch(get: Get) -> OpenMeteoFetch:
    async def fetch(lat: float, lon: float) -> WeatherReply:
        return await _reply(get, air_url(lat, lon))

    return fetch


def pirate_fetch(get: Get) -> PirateFetch:
    async def fetch(key: str, lat: float, lon: float) -> WeatherReply:
        return await _reply(get, pw_url(key, lat, lon))

    return fetch
