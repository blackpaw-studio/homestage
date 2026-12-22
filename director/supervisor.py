"""Keeps a background task alive: an unexpected error is logged and the task restarts with backoff."""

from __future__ import annotations

import logging
import traceback
from collections.abc import Awaitable, Callable

from director.clock import Clock
from director.redact import redact_urls

_LOGGER = logging.getLogger(__name__)

RESTART_START_S = 1.0
RESTART_MAX_S = 60.0


async def supervise(name: str, run: Callable[[], Awaitable[None]], clock: Clock) -> None:
    """Await `run()` until it returns; restart it when it raises. Cancellation propagates.

    The delay doubles from RESTART_START_S to RESTART_MAX_S, and starts over after a run that
    lasted at least RESTART_MAX_S."""
    delay = RESTART_START_S
    while True:
        started = clock.monotonic()
        try:
            await run()
            return
        except Exception as exc:  # noqa: BLE001 - a background task must not end silently
            if clock.monotonic() - started >= RESTART_MAX_S:
                delay = RESTART_START_S
            trace = redact_urls("".join(traceback.format_exception(exc)))
            _LOGGER.error("background task %s failed; restarting in %.0f s\n%s", name, delay, trace)
        await clock.sleep(delay)
        delay = min(delay * 2, RESTART_MAX_S)
