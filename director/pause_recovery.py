"""Recovery for a session the receiver left Paused: after PAUSE_RECOVERY_S send play once
more, and if it still isn't playing give up so the director can start a new session."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

_LOGGER = logging.getLogger(__name__)

PAUSE_RECOVERY_S = 30.0  # paused this long without a Playing report before we act


class PauseRecovery:
    """Each pause is one episode: a task plus a `resumed` future that Playing resolves."""

    def __init__(self, sleep: Callable[[float], Awaitable[None]], monotonic: Callable[[], float],
                 resend: Callable[[float], Awaitable[None]], give_up: Callable[[], None],
                 confirm_s: float) -> None:
        self._sleep = sleep
        self._now = monotonic
        self._resend = resend
        self._give_up = give_up
        self._confirm_s = confirm_s
        self._resumed: asyncio.Future[None] | None = None  # the open episode
        self._tasks: set[asyncio.Task] = set()
        self._cancelled = False

    def on_paused(self) -> None:
        if self._cancelled or self._resumed is not None:
            return
        self._resumed = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(self._run(self._resumed))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def on_playing(self) -> None:
        # The task is left to finish: cancelling it mid-request would drop pyatv's pending
        # request, and the late reply could be matched to the next one.
        resumed, self._resumed = self._resumed, None
        if resumed is not None:
            resumed.set_result(None)

    def cancel(self) -> None:
        """The session is ending: nothing is sent from now on."""
        self._cancelled = True
        current = asyncio.current_task()
        for task in self._tasks:
            if task is not current:
                task.cancel()

    async def _run(self, resumed: asyncio.Future[None]) -> None:
        paused_at = self._now()
        await self._wait(resumed, PAUSE_RECOVERY_S)
        if resumed.done() or self._cancelled:
            return
        _LOGGER.warning("paused for %.0f s", self._now() - paused_at)
        await self._resend(self._now() - paused_at)
        await self._wait(resumed, self._confirm_s)
        if self._cancelled:
            return
        if resumed.done():
            _LOGGER.info("playing again %.0f s after the pause", self._now() - paused_at)
            return
        _LOGGER.warning("still not playing %.0f s after the pause; ending the session", self._now() - paused_at)
        self._give_up()

    async def _wait(self, resumed: asyncio.Future[None], seconds: float) -> None:
        """Until `seconds` pass or playback resumes."""
        if resumed.done():
            return
        timer = asyncio.create_task(self._sleep(seconds))
        try:
            await asyncio.wait({resumed, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()
