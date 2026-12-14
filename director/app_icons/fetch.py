"""Outbound HTTP for app icons: one GET, a total timeout, no redirects, and a cap on the body."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import aiohttp

from director.card.tiles import USER_AGENT

FETCH_TIMEOUT_S = 10.0

CappedFetch = Callable[[str, int], Awaitable[bytes]]  # (url, max body bytes) -> body


class FetchFailed(Exception):
    """A fetch failed. The message never holds the body."""


def http_fetch(session: aiohttp.ClientSession, version: str, timeout_s: float = FETCH_TIMEOUT_S) -> CappedFetch:
    """The real fetch: a generic User-Agent, no cookies sent back, and a 200 or nothing."""
    headers = {"User-Agent": USER_AGENT.format(version=version)}

    async def fetch(url: str, limit: int) -> bytes:
        try:
            async with session.get(url, headers=headers, allow_redirects=False,
                                   timeout=aiohttp.ClientTimeout(total=timeout_s)) as resp:
                if resp.status != 200:
                    raise FetchFailed(f"HTTP {resp.status}")
                if resp.content_length is not None and resp.content_length > limit:
                    raise FetchFailed("too large")
                return await read_capped(resp.content, limit)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise FetchFailed(type(exc).__name__) from None

    return fetch


async def read_capped(content: aiohttp.StreamReader, limit: int) -> bytes:
    """The body, or FetchFailed once it passes `limit` bytes."""
    chunks, total = [], 0
    async for chunk in content.iter_chunked(64 * 1024):
        total += len(chunk)
        if total > limit:
            raise FetchFailed("too large")
        chunks.append(chunk)
    return b"".join(chunks)
