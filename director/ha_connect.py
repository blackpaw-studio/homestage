"""Open Home Assistant websockets, for the director's client and `setup`'s one-off probe."""

from __future__ import annotations

import aiohttp

HA_HEARTBEAT_S = 30.0
HA_CONNECT_TIMEOUT_S = 15.0
# A big install's get_states reply passes aiohttp's 4 MB default; above it the frame reads as a close.
HA_MAX_MSG_BYTES = 64 * 1024 * 1024


class WsConnector:
    """Opens HA websockets on one lazily created aiohttp session; close() at shutdown."""

    def __init__(self) -> None:
        self._session: aiohttp.ClientSession | None = None

    async def __call__(self, url: str) -> aiohttp.ClientWebSocketResponse:
        if self._session is None:
            timeout = aiohttp.ClientTimeout(total=None, connect=HA_CONNECT_TIMEOUT_S)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return await self._session.ws_connect(url, heartbeat=HA_HEARTBEAT_S, max_msg_size=HA_MAX_MSG_BYTES)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
