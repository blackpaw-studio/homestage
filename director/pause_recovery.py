"""A session the receiver left Paused, usually because something else, such as a call, has the HomeView.

After PAUSE_HOLD_S the session is held: play is sent every PROBE_EVERY_S, and how the receiver takes it says
whether the HomeView is free. While it is not, a play goes `loading`, then `paused` within milliseconds. Once
it is, the `paused` stays away, but the old session never plays again, so the director must start a new one.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Collection
from enum import Enum

from director.end_reason import EndReason

_LOGGER = logging.getLogger(__name__)

PAUSE_HOLD_S = 15.0  # paused this long without a Playing report: held
PROBE_EVERY_S = 5.0
PROBE_WINDOW_S = 2.0  # the receiver states this long after a probe are its answer
RELEASED_PROBES = 2  # this many released probes in a row end the hold
NO_ANSWER_S = 40.0  # paused this long without one readable probe: the receiver is gone, not busy
MAX_HOLD_S = 3 * 3600.0  # a freeze of our own making may look like a call; don't wait for it forever


class Probe(str, Enum):
    REFUSED = "refused"
    RELEASED = "released"
    INCONCLUSIVE = "inconclusive"


def read_probe(answered: bool, states: Collection[str | None]) -> Probe:
    """What a probe says, from whether the command succeeded and the receiver states that followed it."""
    if "paused" in states:
        return Probe.REFUSED
    if answered and "loading" in states:
        return Probe.RELEASED
    return Probe.INCONCLUSIVE


class PauseRecovery:
    """Each pause is one episode: a task plus a `resumed` future that Playing resolves.

    `send` asks the receiver to play and returns its reply code, or None with no way to ask. `on_held` reports a hold
    starting (True) and ending in playback (False). `end` ends the session: RELEASED or STUCK_PAUSED.
    """

    def __init__(self, sleep: Callable[[float], Awaitable[None]], monotonic: Callable[[], float],
                 send: Callable[[], Awaitable[int | None]], on_held: Callable[[bool], None],
                 end: Callable[[EndReason], None]) -> None:
        self._sleep = sleep
        self._now = monotonic
        self._send = send
        self._on_held = on_held
        self._end = end
        self._resumed: asyncio.Future[None] | None = None  # the open episode
        self._held_at: float | None = None
        self._answer: list[str | None] | None = None  # states heard in the open probe window
        self._request: asyncio.Task[str | None] | None = None  # the last probe's command (see _send_unless_ending)
        self._tasks: set[asyncio.Task] = set()
        self._cancelled = False

    def on_paused(self) -> None:
        if self._cancelled or self._resumed is not None:
            return
        self._resumed = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(self._run(self._resumed))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def on_receiver_state(self, state: str | None) -> None:
        if self._answer is not None:
            self._answer.append(state)

    def on_playing(self) -> None:
        resumed, self._resumed = self._resumed, None
        if resumed is None:
            return
        resumed.set_result(None)
        if self._held_at is not None:
            self._log_over("playing again")
            self._on_held(False)

    def cancel(self) -> None:
        """The session is ending: nothing is sent from now on. A command already sent is left to finish."""
        self._cancelled = True
        if self._held_at is not None:
            self._log_over("the session is ending")
        current = asyncio.current_task()
        for task in self._tasks:
            if task is not current:
                task.cancel()

    async def _run(self, resumed: asyncio.Future[None]) -> None:
        paused_at = self._now()
        if not await self._still_paused(resumed, PAUSE_HOLD_S):
            return
        self._held_at = held_at = self._now()
        _LOGGER.info("paused for %.0f s: holding the session until the HomeView is free", held_at - paused_at)
        self._on_held(True)
        reason = await self._probe_until_over(resumed, paused_at, held_at)
        if reason is not None:
            self._log_over("the HomeView is free" if reason is EndReason.RELEASED else "giving up on this session")
            self._end(reason)

    async def _probe_until_over(self, resumed: asyncio.Future[None], heard_at: float,
                                held_at: float) -> EndReason | None:
        """Why the session must end; None once it plays again or is ending anyway. `heard_at` is when the
        receiver last answered a probe, to begin with the pause itself."""
        last, last_trouble, released = None, None, 0
        while not (resumed.done() or self._cancelled):
            sent_at = self._now()
            unanswered = last is Probe.INCONCLUSIVE and sent_at - heard_at >= NO_ANSWER_S
            if unanswered or sent_at - held_at >= MAX_HOLD_S:
                return EndReason.STUCK_PAUSED
            answer = await self._probe(resumed)
            if answer is None:
                return None
            probe, trouble = answer
            if (probe, trouble) != (last, last_trouble):
                _LOGGER.info("probe %s%s, %.0f s into the hold", probe.value, f" ({trouble})" if trouble else "",
                             sent_at - held_at)
            released = released + 1 if probe is Probe.RELEASED else 0
            if released == RELEASED_PROBES:
                return EndReason.RELEASED
            last, last_trouble = probe, trouble
            heard_at = heard_at if probe is Probe.INCONCLUSIVE else sent_at
            await self._still_paused(resumed, PROBE_EVERY_S - PROBE_WINDOW_S)
        return None

    async def _probe(self, resumed: asyncio.Future[None]) -> tuple[Probe, str | None] | None:
        """One probe's answer and any trouble with its command; None if playback resumed or the session is ending."""
        self._answer = heard = []
        request = self._ask()
        still_paused = await self._still_paused(resumed, PROBE_WINDOW_S)
        self._answer = None
        if not still_paused:
            return None
        trouble = _trouble(request)
        return read_probe(trouble is None, heard), trouble

    def _ask(self) -> asyncio.Task[str | None] | None:
        """Send play in a task of its own, which nothing here cancels: that would drop pyatv's pending request,
        and the late reply could be matched to the next one. For the same reason only one is out at a time."""
        if self._request is not None and not self._request.done():
            return None
        self._request = asyncio.create_task(self._send_unless_ending())
        return self._request

    async def _send_unless_ending(self) -> str | None:
        """Send play. What went wrong with the command, for the log; None if it succeeded."""
        if self._cancelled:
            return "not sent"
        try:
            code = await self._send()
        except Exception as exc:  # noqa: BLE001 - a failed command makes the probe inconclusive
            return type(exc).__name__  # never its text, which may hold an address
        if code is None:
            return "no way to send play"
        return None if 200 <= code < 300 else f"reply {code}"

    async def _still_paused(self, resumed: asyncio.Future[None], seconds: float) -> bool:
        """Wait `seconds`, or until playback resumes. False if it resumed or the session is ending."""
        if not resumed.done():
            timer = asyncio.create_task(self._sleep(seconds))
            try:
                await asyncio.wait({resumed, timer}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                timer.cancel()
        return not (resumed.done() or self._cancelled)

    def _log_over(self, how: str) -> None:
        held_at, self._held_at = self._held_at, None
        if held_at is not None:
            _LOGGER.info("hold over after %.0f s: %s", self._now() - held_at, how)


def _trouble(request: asyncio.Task[str | None] | None) -> str | None:
    """What is wrong with a probe's command; None if it was answered with success. No request means that the one
    before it is still out."""
    if request is None or not request.done():
        return "no reply yet"
    return "cancelled" if request.cancelled() else request.result()
