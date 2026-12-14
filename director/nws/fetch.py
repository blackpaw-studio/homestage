"""Outbound HTTP for NWS: a GET that returns any status (seeding must tell a 404 from a failure), with a total
timeout, no redirects, and a cap on the body. Transport errors, timeouts and oversize bodies raise."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import aiohttp

from director.app_icons.fetch import FetchFailed, read_capped
from director.nws.parse import point

USER_AGENT = "HomeStage/{version} (+https://github.com/blackpaw-studio/homestage)"
ACCEPT = "application/geo+json"
API = "https://api.weather.gov"
FETCH_TIMEOUT_S = 10.0
MAX_BODY_BYTES = 2 * 1024 * 1024


def alerts_url(lat: float, lon: float) -> str:
    """Active alerts for a point."""
    return f"{API}/alerts/active?point={point(lat, lon)}"


def points_url(lat: float, lon: float) -> str:
    """The point's forecast metadata: 200 inside the NWS's coverage, 404 outside it."""
    return f"{API}/points/{point(lat, lon)}"


@dataclass(frozen=True)
class NwsReply:
    status: int
    body: bytes


NwsFetch = Callable[[str], Awaitable[NwsReply]]


class NwsFetchFailed(Exception):
    """The request did not produce a reply. The message never holds the body."""


def nws_fetch(session: aiohttp.ClientSession, version: str, timeout_s: float = FETCH_TIMEOUT_S) -> NwsFetch:
    """The real fetch. The User-Agent names the project, never the person running it."""
    headers = {"User-Agent": USER_AGENT.format(version=version), "Accept": ACCEPT}

    async def fetch(url: str) -> NwsReply:
        try:
            async with session.get(url, headers=headers, allow_redirects=False,
                                   timeout=aiohttp.ClientTimeout(total=timeout_s)) as resp:
                if resp.content_length is not None and resp.content_length > MAX_BODY_BYTES:
                    raise NwsFetchFailed("too large")
                return NwsReply(resp.status, await read_capped(resp.content, MAX_BODY_BYTES))
        except FetchFailed as exc:
            raise NwsFetchFailed(str(exc)) from None
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise NwsFetchFailed(type(exc).__name__) from None

    return fetch
