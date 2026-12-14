"""Check a Pirate Weather key with one call, so a typo is caught on save instead of silently falling back later."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Literal

from director.weather.fetch import PirateFetch, WeatherFetchFailed

KeyCheck = Literal["ok", "rejected", "unreachable"]
KeyChecker = Callable[[str, float, float], Awaitable[KeyCheck]]  # (key, lat, lon)
REJECTED_STATUSES = frozenset({401, 403})


def pirate_key_checker(fetch: PirateFetch) -> KeyChecker:
    """`ok` on a 200, `rejected` on a 401 or 403, `unreachable` for anything else (the key is then unverified, not
    wrong). Nothing here keeps or logs the key."""

    async def check(key: str, lat: float, lon: float) -> KeyCheck:
        try:
            reply = await fetch(key, lat, lon)
        except WeatherFetchFailed:
            return "unreachable"
        if reply.status == 200:
            return "ok"
        return "rejected" if reply.status in REJECTED_STATUSES else "unreachable"

    return check
