"""Seamless switching's side effects: one AirPlay session, many source pipelines, one splicer.

The runner hands this driver the machine's session actions.
`StartSession` opens the AirPlay session on a first source; `SwitchSource` and `HoldSource` start
a new pipeline in its own dir while the live one keeps feeding, then cut the splicer over and stop
the old one; `StopSession` closes everything.

Two generations keep late events out. The session generation bumps only when the session opens
or closes: receiver events (SessionStarted, SessionHeld, SessionEnded, StartFailed) carry only it, so
a cast-over during a switch still counts. The source generation bumps on every switch, hold and
close: source events (SourceReady, SourceFailed) carry both, so a superseded switch or a retired
pipeline can never move the machine.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from director import machine as m
from director.end_reason import EndReason
from director.pause_recovery import PAUSE_HOLD_S
from director.redact import redact_urls
from director.clock import Clock
from director.release_limit import Releases
from director.remuxer import HoldParams, RemuxParams, describe_params
from director.rules import Source
from director.settings import EffectiveSettings

if TYPE_CHECKING:
    from director.runner import RemuxerLike, SenderLike, SessionLike, SplicerLike

_LOGGER = logging.getLogger(__name__)

# (event, session generation, source generation or None)
Enqueue = Callable[[Any, int, "int | None"], None]


@dataclass(frozen=True, eq=False)
class _Pipe:
    """One source pipeline: its remuxer and the splicer's id and dir for it."""

    remuxer: RemuxerLike
    src_id: int
    src_dir: Path
    hold: bool = False


class SeamlessDriver:
    def __init__(self, sender: SenderLike, splicer: SplicerLike, source_remuxers: Callable[[Path], RemuxerLike],
                 settings: Callable[[], EffectiveSettings], enqueue: Enqueue,
                 params_for: Callable[[Source], RemuxParams], start_failure_event: Callable[[Exception], Any],
                 clock: Clock) -> None:
        self._clock = clock
        self._closed_at: float | None = None  # when the last session that got as far as a start was closed
        self._sender = sender
        self._splicer = splicer
        self._source_remuxers = source_remuxers
        self._settings = settings
        self._enqueue = enqueue
        self._params_for = params_for
        self._start_failure_event = start_failure_event
        self._session_gen = 0
        self._source_gen = 0
        self._src_counter = 0
        self._session: SessionLike | None = None
        self._start_task: asyncio.Task | None = None
        self._live: _Pipe | None = None
        self._pending: tuple[asyncio.Task, _Pipe] | None = None
        self._retiring: set[_Pipe] = set()
        # The live pipeline failed and nothing has been cut in since: the receiver may starve, and
        # its close then is ours, not a dismissal (see _on_ended).
        self._live_failed = False
        self._session_held = False  # something else, such as a call, has the HomeView
        self._releases = Releases()  # outlives sessions and shows: it is about the receiver

    def is_current(self, generation: int | None, source_generation: int | None) -> bool:
        return ((generation is None or generation == self._session_gen)
                and (source_generation is None or source_generation == self._source_gen))

    async def execute(self, action: Any) -> None:
        match action:
            case m.StartSession(desired=want):
                await self.close()
                self._start_task = asyncio.create_task(self._open(self._session_gen, self._source_gen, want))
            case m.StopSession():
                await self.close()
            case m.SwitchSource(desired=want):
                await self._switch(want, hold=False)
            case m.HoldSource(desired=want):
                await self._switch(want, hold=True)

    def forget_releases(self) -> None:
        """A person asked for the screen (Play now or Resume): restarts after a release are free again."""
        self._releases = self._releases.forgotten()

    async def close(self) -> None:
        """Close the session: afterwards no AirPlay session, no pipeline and an empty playlist dir."""
        self._session_gen += 1
        self._source_gen += 1
        self._live_failed = False
        self._session_held = False
        self._releases = self._releases.stopped_playing(self._clock.monotonic())
        start_task, self._start_task = self._start_task, None
        if start_task is not None or self._session is not None:
            self._closed_at = self._clock.monotonic()
        await _cancel(start_task)
        await self._cancel_pending()
        session, self._session = self._session, None
        if session is not None:
            try:
                await session.stop()
            except Exception:  # noqa: BLE001 - close must finish
                _LOGGER.exception("session stop failed")
        live, self._live = self._live, None
        pipes, self._retiring = {*self._retiring, *((live,) if live is not None else ())}, set()
        for pipe in pipes:
            await _stop(pipe)
        try:
            await self._splicer.close()
        except Exception:  # noqa: BLE001 - close must finish
            _LOGGER.exception("splicer close failed")

    # ---- opening ---------------------------------------------------------------------------

    def _new_pipe(self, hold: bool = False) -> _Pipe:
        src_id = self._src_counter
        self._src_counter += 1
        src_dir = self._splicer.source_dir(src_id)
        return _Pipe(self._source_remuxers(src_dir), src_id, src_dir, hold)

    async def _open(self, gen: int, src_gen: int, want: m.Desired) -> None:
        source = self._settings().source(want.source_id)
        if source is None:  # deleted between evaluation and start
            self._enqueue(m.StartFailed(m.StartFailure.ERROR), gen, None)
            return
        params = self._params_for(source)
        _LOGGER.info("session start: source=%s previous_end=%s", describe_params(params), self._previous_end_age())
        try:
            self._splicer.open()
            pipe = self._live = self._new_pipe()
            await pipe.remuxer.start(params)
            self._splicer.cut_to(pipe.src_id, pipe.src_dir)
            url = self._splicer.url()  # the session's own URL, never one the receiver has seen before
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - a failed first source is a retryable start failure
            _LOGGER.warning("remux start failed: %s", redact_urls(str(exc)))
            self._enqueue(m.StartFailed(m.StartFailure.REMUX), gen, None)  # its StopSession cleans up
            return
        try:
            session = await self._sender.play(url)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - mapped to a machine event
            self._enqueue(self._start_failure_event(exc), gen, None)
            return
        self._session = session
        self._releases = self._releases.opened(self._clock.monotonic())
        session.ended.add_done_callback(lambda fut: self._on_ended(fut, gen))
        session.watch_hold(lambda held: self._on_hold(held, gen))
        self._watch(pipe, gen, src_gen)
        _LOGGER.info("session started")
        self._enqueue(m.SessionStarted(), gen, None)

    def _previous_end_age(self) -> str:
        if self._closed_at is None:
            return "none"
        return f"{round(self._clock.monotonic() - self._closed_at)}s"

    def _on_hold(self, held: bool, gen: int) -> None:
        if gen != self._session_gen:
            return
        self._session_held = held
        now = self._clock.monotonic()
        self._releases = (self._releases.stopped_playing(now - PAUSE_HOLD_S) if held  # that long into the pause
                          else self._releases.resumed(now))
        self._enqueue(m.SessionHeld() if held else m.SessionResumed(), gen, None)

    def _on_ended(self, fut: asyncio.Future, gen: int) -> None:
        """A receiver-side end. While our live source is dead the receiver starves and closes on its
        own, possibly long after the sender's grace: that is our failure (connection_lost, retry),
        never a receiver_stopped dismissal. A cast-over (taken_over) is a positive signal and stands.
        A release too many in a row is no call: a stuck pause, which spends a retry."""
        if fut.cancelled():
            return
        reason = fut.result()
        if reason is EndReason.RECEIVER_STOPPED and self._live_failed and gen == self._session_gen:
            _LOGGER.info("receiver closed while our source was down: connection_lost, not receiver_stopped")
            reason = EndReason.CONNECTION_LOST
        if reason is EndReason.RELEASED and gen == self._session_gen:
            self._releases = self._releases.released()
            if self._releases.exceeded:
                _LOGGER.warning("released %d times in a row without steady play: stuck_paused, not released",
                                self._releases.short)
                reason = EndReason.STUCK_PAUSED
        self._enqueue(m.SessionEnded(reason), gen, None)

    def _watch(self, pipe: _Pipe, gen: int, src_gen: int) -> None:
        """A live pipeline's failure: reported to the session as non-terminal (so a receiver close
        just after it still counts as ours), then a source failure (see _source_failure)."""
        session = self._session

        def on_failed(fut: asyncio.Future) -> None:
            if fut.cancelled():
                return
            detail = fut.result()
            if pipe is self._live:
                self._live_failed = True  # kept even when a pending switch makes the event below stale
            if session is not None:
                session.report_source_failure(detail, terminal=False)
            self._enqueue(self._source_failure(pipe, detail), gen, src_gen)

        pipe.remuxer.failed.add_done_callback(on_failed)

    def _source_failure(self, pipe: _Pipe, detail: str) -> Any:
        """A dead hold card has nothing to fall back to, so it ends the session as connection_lost (a fresh
        session retry), unless the session is held: a fresh one would take the screen from what is using it."""
        if pipe.hold and not self._session_held:
            return m.SessionEnded(EndReason.CONNECTION_LOST)
        return m.SourceFailed(detail)

    # ---- switching -------------------------------------------------------------------------

    async def _switch(self, want: m.Desired, hold: bool) -> None:
        self._source_gen += 1
        gen, src_gen = self._session_gen, self._source_gen
        await self._cancel_pending()
        source = self._settings().source(want.source_id)
        if source is None and not hold:
            self._enqueue(m.SourceFailed("source deleted"), gen, src_gen)
            return
        params = HoldParams(want.source_id if source is None else source.name) if hold else self._params_for(source)
        pipe = self._new_pipe(hold)
        task = asyncio.create_task(self._run_switch(gen, src_gen, pipe, params))
        self._pending = (task, pipe)

    async def _run_switch(self, gen: int, src_gen: int, pipe: _Pipe, params: RemuxParams) -> None:
        try:
            await pipe.remuxer.start(params)
            self._splicer.cut_to(pipe.src_id, pipe.src_dir)
        except asyncio.CancelledError:
            await _stop(pipe)
            raise
        except Exception as exc:  # noqa: BLE001 - a source that cannot get ready is a source failure
            _LOGGER.warning("%s start failed: %s", "hold card" if pipe.hold else "source", redact_urls(str(exc)))
            self._clear_pending(pipe)
            await _stop(pipe)
            self._enqueue(self._source_failure(pipe, str(exc)), gen, src_gen)
            return
        # Cut over: from here nothing may cancel this task, and the new pipe is live.
        self._clear_pending(pipe)
        old, self._live = self._live, pipe
        self._live_failed = False
        self._watch(pipe, gen, src_gen)
        if not pipe.hold:
            self._enqueue(m.SourceReady(), gen, src_gen)
        if old is not None:
            self._retiring.add(old)
            await _stop(old)
            self._retiring.discard(old)

    def _clear_pending(self, pipe: _Pipe) -> None:
        if self._pending is not None and self._pending[1] is pipe:
            self._pending = None

    async def _cancel_pending(self) -> None:
        pending, self._pending = self._pending, None
        if pending is not None:
            await _cancel(pending[0])


async def _cancel(task: asyncio.Task | None) -> None:
    if task is None or task.done():
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def _stop(pipe: _Pipe) -> None:
    try:
        await pipe.remuxer.stop()
    except Exception:  # noqa: BLE001 - stopping must finish
        _LOGGER.exception("source %d stop failed", pipe.src_id)
