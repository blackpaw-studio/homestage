"""PIN pairing with any pyatv protocol: the receiver wizard pairs AirPlay, Add Apple TV pairs AirPlay and Companion.

pyatv's `pair` is injected so tests fake it. pyatv errors become `PairingFailed(kind)` carrying
only a code, never pyatv's message text. Credentials come back as `Credentials`, whose repr is
redacted. Nothing here writes AIRPLAY_CLIENT_NAME: only receiver code and boot do (plan W3).
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

from pyatv import exceptions as pyatv_exc

from director.config import Credentials

_LOGGER = logging.getLogger(__name__)

PIN_PATTERN = re.compile(r"^[0-9]{4}$")

PairFn = Callable[..., Awaitable[Any]]

UNREACHABLE = (OSError, asyncio.TimeoutError, pyatv_exc.ConnectionFailedError, pyatv_exc.ConnectionLostError,
               pyatv_exc.NoServiceError)


class PairingFailed(Exception):
    """kind: pin_mismatch | unreachable | refused."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def _failure(exc: BaseException, pin_stage: bool) -> PairingFailed:
    if isinstance(exc, UNREACHABLE):
        return PairingFailed("unreachable")
    if pin_stage and isinstance(exc, (pyatv_exc.PairingError, pyatv_exc.AuthenticationError)):
        return PairingFailed("pin_mismatch")
    return PairingFailed("refused")


class PairingHandle:
    """One pairing with one receiver. Each `begin` shows a new PIN (and drops the previous attempt)."""

    def __init__(self, open_handler: Callable[[], Awaitable[Any]]) -> None:
        self._open = open_handler
        self._handler: Any = None

    def __repr__(self) -> str:
        return "PairingHandle()"

    async def begin(self) -> None:
        await self.close()
        try:
            self._handler = await self._open()
            await self._handler.begin()
        except Exception as exc:  # noqa: BLE001 - mapped to a code; pyatv text is dropped
            _LOGGER.warning("pairing could not start: %s", type(exc).__name__)
            raise _failure(exc, pin_stage=False) from None

    async def finish(self, pin: str) -> Credentials:
        if not PIN_PATTERN.fullmatch(pin):
            raise ValueError("the PIN is four digits")
        if self._handler is None:
            raise PairingFailed("refused")
        try:
            self._handler.pin(pin)
            await self._handler.finish()
            value = self._handler.service.credentials
        except Exception as exc:  # noqa: BLE001 - mapped to a code; pyatv text is dropped
            _LOGGER.info("pairing did not finish: %s", type(exc).__name__)
            raise _failure(exc, pin_stage=True) from None
        if not value:
            raise PairingFailed("refused")
        return Credentials(str(value))

    async def close(self) -> None:
        handler, self._handler = self._handler, None
        if handler is None:
            return
        try:
            await handler.close()
        except Exception as exc:  # noqa: BLE001 - closing must not fail the wizard
            _LOGGER.info("closing a pairing failed: %s", type(exc).__name__)


def open_pairing(pair: PairFn, config: Callable[[], Any], protocol: Any, **kwargs: Any) -> PairingHandle:
    """A handle that pairs `protocol` on the device `config()` describes (built fresh at each begin)."""

    async def open_handler() -> Any:
        return await pair(config(), protocol, asyncio.get_running_loop(), **kwargs)

    return PairingHandle(open_handler)
