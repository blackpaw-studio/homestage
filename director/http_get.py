"""A bounded outbound GET: any status comes back, with a total timeout, no redirects, and a cap on the body.

Transport errors, timeouts and oversize bodies raise FetchFailed (its message never holds the body). Each caller
wraps this with its own User-Agent and Accept headers.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

import aiohttp

from director.app_icons.fetch import FetchFailed, read_capped

USER_AGENT = "HomeStage/{version} (+https://github.com/blackpaw-studio/homestage)"


@dataclass(frozen=True)
class Reply:
    status: int
    body: bytes


Get = Callable[[str], Awaitable[Reply]]


def capped_get(session: aiohttp.ClientSession, headers: Mapping[str, str], max_body: int, timeout_s: float) -> Get:
    async def get(url: str) -> Reply:
        try:
            async with session.get(url, headers=headers, allow_redirects=False,
                                   timeout=aiohttp.ClientTimeout(total=timeout_s)) as resp:
                if resp.content_length is not None and resp.content_length > max_body:
                    raise FetchFailed("too large")
                return Reply(resp.status, await read_capped(resp.content, max_body))
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise FetchFailed(type(exc).__name__) from None

    return get
