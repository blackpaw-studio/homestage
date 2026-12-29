"""Runner: reconciles what should play (the evaluator) with what is playing (the machine).

Each pass advances the HA activation history, prunes expired dismissals, asks the
evaluator for the desired (rule, source) and feeds a DesiredChanged event to the
machine when it differs from the playing one; then it executes the actions. It
sleeps until the evaluator's next_wake, a retry, a command, an HA change or a
settings save. All transitions happen in the run() task, so they are serialized.
Session/remuxer events carry a session generation; events from a session that was
already stopped are dropped.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, Protocol

from director import machine as m
from director.clock import Clock
from director.end_reason import EndReason
from director.evaluator import (
    MANUAL,
    Desired,
    Inputs,
    Manual,
    Rotation,
    Suppression,
    HELD,
    advance_held,
    held_matches,
    sports_matches,
    desired,
    next_fire,
    next_local_midnight,
    next_wake,
    rotation_cursor,
    record_fire,
    rotation_suppressions,
    rule_outlook,
    screen_suppressions,
    suppression_for,
)
from director.expiry import expiry_instant
from director.ha import EntityData
from director.receiver_runtime import ReceiverNotReady
from director.redact import redact_urls
from director.now_playing_state import NpState
from director.rules import CardSource, NowPlayingSource, Source, StreamSource
from director.remuxer import CardParams, CompositeParams, RemuxParams
from director.seamless import SeamlessDriver
from director.sender import (
    CredentialsRejected,
    DeviceUnreachable,
    EndedDuringStart,
    NotPlaying,
    ReceiverBusy,
    RegistrationFailed,
)
from director.settings import EffectiveSettings, NoSource, UnknownSource
from director.state_store import LastShow, Persisted
from director.sun import Sun
from director.weather_rules import NO_WEATHER, WeatherReaders, weather_matches, weather_status

_LOGGER = logging.getLogger(__name__)

PLAY_NOW_DURATION = timedelta(minutes=60)
MAX_SLEEP_S = 60.0  # re-check the wall clock at least this often
MANUAL_NAME = "Play now"
_MAX_DUE_STEPS = 8

__all__ = ["NoSource", "Runner", "UnknownSource"]

_STATE_NAMES = {
    m.Idle: "idle", m.Starting: "starting", m.Playing: "playing", m.Retrying: "retrying", m.Halted: "halted",
    m.Unconfigured: "unconfigured", m.Suspended: "setup", m.Held: "starting", m.Waiting: "waiting",
}
# Commands that need a receiver; while none is set up (or the wizard has it) they raise ReceiverNotReady.
_NOT_READY = (m.Unconfigured, m.Suspended)


class SessionLike(Protocol):
    ended: asyncio.Future

    def report_source_failure(self, detail: str, terminal: bool = True) -> None: ...

    def watch_hold(self, on_change: Callable[[bool], None]) -> None: ...

    async def stop(self) -> None: ...


class SenderLike(Protocol):
    async def play(self, url: str) -> SessionLike: ...


class RemuxerLike(Protocol):
    failed: asyncio.Future

    async def start(self, params: RemuxParams) -> str: ...

    async def stop(self) -> None: ...


class SplicerLike(Protocol):
    def source_dir(self, src_id: int) -> Path: ...

    def url(self) -> str: ...

    def open(self) -> None: ...

    def cut_to(self, src_id: int, src_dir: Path) -> None: ...

    async def close(self) -> None: ...


class StoreLike(Protocol):
    def load(self) -> Persisted: ...

    def save(self, state: Persisted) -> None: ...


class HaStatesLike(Protocol):
    @property
    def connected(self) -> bool: ...

    @property
    def status(self) -> str: ...

    def states(self) -> Mapping[str, str]: ...

    def entity(self, entity_id: str) -> EntityData | None: ...


class NowPlayingLike(Protocol):
    def snapshot(self) -> Mapping[str, NpState]:
        """Each paired Apple TV's state by device id, taken once per refresh."""
        ...


class _NoAppleTvs:
    def snapshot(self) -> Mapping[str, NpState]:
        return {}


@dataclass(frozen=True)
class _Queued:
    event: Any
    generation: int | None = None  # None: a command, never stale
    ack: asyncio.Future | None = None
    source_generation: int | None = None  # source events: also stale once the source moved on


@dataclass(frozen=True)
class _PlayNow:
    source_id: str
    duration: timedelta = PLAY_NOW_DURATION


@dataclass(frozen=True)
class _Resume:
    """Clear the global skip and every suppression."""


_NEEDS_RECEIVER = (_PlayNow, _Resume, m.SkipToday)


def _window_dict(start: datetime | None, end: datetime | None) -> dict | None:
    return None if start is None else {"start": start, "end": end}


class Runner:
    def __init__(
        self,
        tz: Callable[[], tzinfo],
        sender: SenderLike,
        source_remuxers: Callable[[Path], RemuxerLike],
        splicer: SplicerLike,
        store: StoreLike,
        clock: Clock,
        settings: Callable[[], EffectiveSettings],
        sun: Sun,
        ha: HaStatesLike,
        max_sleep_s: float = MAX_SLEEP_S,
        configured: bool = True,
        now_playing: NowPlayingLike | None = None,
        weather: WeatherReaders = NO_WEATHER,
        sports: Callable[[str], EntityData | None] = lambda _team: None,
    ) -> None:
        # The driver owns the one AirPlay session and the per-source pipelines behind it.
        self._driver = SeamlessDriver(sender, splicer, source_remuxers, settings, self._enqueue,
                                      remux_params, self._start_failure_event, clock)
        self._tz = tz
        self._settings = settings
        self._sun = sun
        self._ha = ha
        self._now_playing = _NoAppleTvs() if now_playing is None else now_playing
        self._weather = weather
        self._sports = sports
        self._max_sleep_s = max_sleep_s
        self._store = store
        self._clock = clock
        self._state: m.State = m.Idle() if configured else m.Unconfigured()
        self._queue: asyncio.Queue[_Queued] = asyncio.Queue()
        self._ha_history: dict = {}
        self._popups: dict = {}  # open ha_event windows: in memory only, a restart loses them
        self._persisted = Persisted()
        self._manual: Manual | None = None
        self._rotation: Rotation | None = None  # in memory only: a restart begins at the top
        self._last_end_reason: str | None = None
        self._error: str | None = None
        self._error_at: datetime | None = None
        self._session_started_at: datetime | None = None
        self._dirty = False
        self._shutting_down = False

    def settings_changed(self) -> None:
        """Wake the run loop so new settings are evaluated now rather than at the next due time."""
        self._queue.put_nowait(_Queued(None))

    def ha_changed(self) -> None:
        """An HA entity changed or the link went up/down: re-evaluate now."""
        self._queue.put_nowait(_Queued(None))

    def ha_entity_changed(self, entity_id: str, before: EntityData | None, after: EntityData) -> None:
        """A tracked entity's state changed live (never a snapshot): open or extend the pop-up windows it fires."""
        popups = record_fire(self._popups, self._settings().rules, entity_id, before, after, self._clock.now())
        if popups != self._popups:
            self._popups = popups
            self._queue.put_nowait(_Queued(None))

    def now_playing_changed(self) -> None:
        """An Apple TV's play state, app or link changed: re-evaluate now."""
        self._queue.put_nowait(_Queued(None))

    def weather_changed(self) -> None:
        """A built-in weather source (NWS alerts, the rain nowcast) has new data: re-evaluate now."""
        self._queue.put_nowait(_Queued(None))

    def agenda_changed(self) -> None:
        """`agenda.today` changed (an event ended, a calendar fetch landed): re-evaluate now."""
        self._queue.put_nowait(_Queued(None))

    def sports_changed(self) -> None:
        """A wanted team's built-in score changed, went stale or stopped lingering: re-evaluate now."""
        self._queue.put_nowait(_Queued(None))

    # ---- control API ----------------------------------------------------------------

    def _inputs(self) -> Inputs:
        p = self._persisted
        return Inputs(self._settings(), self._sun, self._tz(), self._ha_history, p.suppressions, p.skip_until,
                      self._manual, self._rotation, self._popups)

    def _playing(self) -> Desired | None:
        return self._state.desired if isinstance(self._state, m.ACTIVE) else None

    def _current_dict(self, d: Desired | None) -> dict | None:
        if d is None:
            return None
        settings = self._settings()
        rule = settings.rule(d.rule_id)
        source = settings.source(d.source_id)
        trigger = rule.trigger if rule is not None and d.rule_id != MANUAL else None
        kind, cap = "window", None
        if d.rule_id == MANUAL:
            kind = "manual"
        elif isinstance(trigger, HELD):
            track = self._ha_history.get(trigger)
            kind = "sensor" if track is None or track.cleared_at is None else "hold"
            cap = None if trigger.max_min is None else d.start + timedelta(minutes=trigger.max_min)
        if d.rotation is not None:
            kind = "rotation"
        return {
            "rule_id": d.rule_id,
            "rule_name": MANUAL_NAME if d.rule_id == MANUAL else (rule.name if rule else d.rule_id),
            "source_id": d.source_id,
            "source_name": source.name if source else d.source_id,
            "start": d.start,
            "until": d.until,
            # window: a sun/schedule end; rotation: this rotate rule's slot end; sensor: while the HA entity or Apple TV still matches
            # (until is the cap or null); hold: it cleared and plays out its hold; manual: Play now.
            "until_kind": kind,
            "max_until": cap,
            "rotation": None if d.rotation is None else {
                "index": d.rotation.index, "count": d.rotation.count,
                "next_rule_id": d.rotation.next_rule_id, "slot_ends_at": d.rotation.slot_end},
        }

    def _sun_day(self, day) -> dict[str, Any]:
        def interval(rising: bool) -> dict | None:
            span = self._sun.golden_hour(day, rising)
            return None if span is None else {"start": span[0], "end": span[1]}

        return {"sunrise": self._sun.sunrise(day), "sunset": self._sun.sunset(day),
                "golden_hour_morning": interval(True), "golden_hour_evening": interval(False)}

    def status(self) -> dict[str, Any]:
        now = self._clock.now()
        state, inputs = self._state, self._inputs()
        playing = self._playing()
        skip = inputs.skip_until if inputs.skip_until is not None and inputs.skip_until > now else None
        skipped = isinstance(state, m.Idle) and skip is not None
        upcoming = next_fire(now, inputs, playing.rule_id if playing else None)
        today = now.astimezone(self._tz()).date()
        show = self._persisted.last_show
        return {
            "state": "backoff_today" if skipped else _STATE_NAMES[type(state)],
            "receiver": _receiver_status(state),
            "enabled": inputs.settings.enabled,
            "current": self._current_dict(playing),
            "next": None if upcoming is None else
            {"rule_id": upcoming.rule_id, "rule_name": upcoming.rule_name, "at": upcoming.at},
            "ha": self._ha.status,
            # Only the overlay with virtual entities (the agenda) has any; plain HA states don't.
            "calendar_errors": getattr(self._ha, "calendar_errors", dict)(),
            "weather": weather_status(self._weather, now),
            "skip_until": skip,
            "rules": [{"rule_id": o.rule_id, "at": o.at} for o in rule_outlook(now, inputs)],
            "sun": {"today": self._sun_day(today), "tomorrow": self._sun_day(today + timedelta(days=1))},
            "sunset_today": self._sun.sunset(today),
            "sunset_tomorrow": self._sun.sunset(today + timedelta(days=1)),
            "retry_at": state.due if isinstance(state, m.Retrying) else None,
            "session_started_at": self._session_started_at if isinstance(state, m.Playing) else None,
            "last_show": None if show is None else {
                "ended_at": show.ended_at, "reason": show.reason, "rule_id": show.rule_id,
                "source_id": show.source_id},
            "backoff_cause": "skipped" if skipped else None,
            "error_at": self._error_at,
            "current_window": None if playing is None else _window_dict(playing.start, playing.until),
            "next_window": None if upcoming is None or upcoming.window is None else
            _window_dict(upcoming.window.start, upcoming.window.end),
            "last_end_reason": self._last_end_reason,
            "retry_attempt": getattr(state, "attempt", 0),
            "backoff_until": skip if skipped else None,
            "error": self._error,
            "paused": self._paused(now),
        }

    def _paused(self, now: datetime) -> dict[str, Any]:
        p, settings = self._persisted, self._settings()

        def entry(s: Suppression) -> dict:
            rule = settings.rule(s.rule_id)
            return {"rule_id": s.rule_id, "rule_name": rule.name if rule else s.rule_id, "until": s.expires_at}

        skip = p.skip_until if p.skip_until is not None and p.skip_until > now else None
        return {"skip_until": skip, "suppressed": [entry(s) for s in p.suppressions if s.expires_at > now]}

    def _resolve_source(self, source_id: str | None) -> str:
        settings = self._settings()
        if source_id is not None:
            if settings.source(source_id) is None:
                raise UnknownSource(source_id)
            return source_id
        for rule in settings.rules:
            if rule.enabled and settings.source(rule.source_id) is not None:
                return rule.source_id
        if settings.sources:
            return settings.sources[0].id
        raise NoSource("no source to play")

    async def play_now(self, source_id: str | None = None, duration_min: int | None = None) -> None:
        """Play a source for duration_min (default an hour) above every rule. Raises UnknownSource or NoSource."""
        duration = PLAY_NOW_DURATION if duration_min is None else timedelta(minutes=duration_min)
        await self._command(_PlayNow(self._resolve_source(source_id), duration))

    async def stop(self) -> None:
        await self._command(m.Stop())

    async def skip_today(self) -> None:
        await self._command(m.SkipToday())

    async def resume(self) -> None:
        """Undo every pause (skip and all suppressions); the reconciler then plays what is due."""
        await self._command(_Resume())

    async def suspend_receiver(self) -> None:
        """Hand the receiver to the setup wizard: returns once the session and remuxer are stopped."""
        await self._command(m.Suspend())

    async def resume_receiver(self, reconfigured: bool, lost: str | None = None) -> None:
        """The wizard is done: a new receiver (reconfigured), the old one restored, or (with
        `lost`) the old one could not be put back, which halts with that reason."""
        await self._command(m.ResumeReceiver(reconfigured, lost))

    async def _command(self, event: Any) -> None:
        if isinstance(event, _NEEDS_RECEIVER) and isinstance(self._state, _NOT_READY):
            raise ReceiverNotReady("no receiver is set up")  # fast path; the run loop checks again
        ack = asyncio.get_running_loop().create_future()
        self._queue.put_nowait(_Queued(event, ack=ack))
        await ack

    # ---- main loop ---------------------------------------------------------------------

    async def run(self) -> None:
        self._restore()
        try:
            while not self._shutting_down:
                await self._apply_due()
                if self._shutting_down:
                    break
                item = await self._wait(self._seconds_to_wake())
                while item is not None and not self._shutting_down:
                    await self._apply_queued(item)
                    item = self._queue.get_nowait() if not self._queue.empty() else None
        finally:
            await self._driver.close()
            self._fail_pending_acks()

    async def shutdown(self) -> None:
        """Stop the session and remuxer and end run() (SIGTERM)."""
        _LOGGER.info("shutting down")
        self._shutting_down = True
        self._queue.put_nowait(_Queued(None))

    def _restore(self) -> None:
        self._persisted = self._store.load()
        self._prune(self._clock.now())
        if self._persisted.skip_until is not None:
            _LOGGER.info("restored skip until %s", self._persisted.skip_until.isoformat())
        if self._dirty:
            self._persist()

    async def _wait(self, seconds: float) -> _Queued | None:
        getter = asyncio.create_task(self._queue.get())
        timer = asyncio.create_task(self._clock.sleep(seconds))
        try:
            await asyncio.wait({getter, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()
        if getter.done():
            return getter.result()
        getter.cancel()
        try:
            await getter
        except asyncio.CancelledError:
            pass
        # Lost race: the item was dequeued just as we cancelled; keep it.
        return getter.result() if getter.done() and not getter.cancelled() else None

    def _fail_pending_acks(self) -> None:
        while not self._queue.empty():
            item = self._queue.get_nowait()
            if item.ack is not None and not item.ack.done():
                item.ack.set_result(None)

    # ---- reconciliation -------------------------------------------------------------------

    def _prune(self, now: datetime) -> None:
        p = self._persisted
        kept = tuple(s for s in p.suppressions if s.expires_at > now)
        skip = p.skip_until if p.skip_until is not None and p.skip_until > now else None
        if kept != p.suppressions or skip != p.skip_until:
            self._persisted = replace(p, suppressions=kept, skip_until=skip)
            self._dirty = True
        if self._manual is not None and self._manual.until <= now:
            self._manual = None

    def _refresh(self, now: datetime) -> None:
        rules = self._settings().rules
        matches = held_matches(self._ha.states(), self._ha.connected, self._now_playing.snapshot(),
                               lambda trigger: weather_matches(trigger, self._weather, now),
                               lambda trigger: sports_matches(trigger, self._sports(trigger.team)))
        self._ha_history = advance_held(self._ha_history, rules, matches, now,
                                        lambda trigger: expiry_instant(trigger, self._ha.entity))
        self._prune(now)
        # Stored at the same `now` desired() is evaluated with (see _apply_due), so the cursor is stable.
        self._rotation = rotation_cursor(now, self._inputs())

    def _due_event(self, now: datetime) -> Any | None:
        state = self._state
        if isinstance(state, (m.Halted, *_NOT_READY)):
            return None
        if isinstance(state, m.Waiting) and not state.released:
            return None  # something else has the screen: what to show is decided when it lets go
        want = desired(now, self._inputs())
        if want != self._playing() or isinstance(state, (m.Held, m.Waiting)):  # these are always left at once
            return m.DesiredChanged(want)
        if isinstance(state, m.Retrying) and now >= state.due:
            return m.RetryDue()
        return None

    def _seconds_to_wake(self) -> float:
        now = self._clock.now()
        candidates = [now + timedelta(seconds=self._max_sleep_s)]
        wake = next_wake(now, self._inputs())
        if wake is not None:
            candidates.append(wake)
        if isinstance(self._state, m.Retrying):
            candidates.append(self._state.due)
        return max(0.0, (min(candidates) - now).total_seconds())

    async def _apply_due(self) -> None:
        for _ in range(_MAX_DUE_STEPS):
            now = self._clock.now()
            self._refresh(now)
            event = self._due_event(now)
            if event is None:
                break
            await self._apply(event)
        if self._dirty:
            self._persist()

    async def _apply_queued(self, item: _Queued) -> None:
        try:
            if item.event is None:
                if item.ack is not None:
                    await self._apply_due()
                return
            if self._stale(item):
                _LOGGER.debug("dropping stale %s", type(item.event).__name__)
                return
            if isinstance(self._state, _NOT_READY) and isinstance(item.event, _NEEDS_RECEIVER):
                if item.ack is not None and not item.ack.done():
                    item.ack.set_exception(ReceiverNotReady("no receiver is set up"))
                return
            if isinstance(item.event, m.ResumeReceiver) and item.event.reconfigured:
                self._error = self._error_at = None
            if isinstance(item.event, (_PlayNow, _Resume)):
                self._driver.forget_releases()
            if isinstance(item.event, _PlayNow):
                self._set_manual(item.event.source_id, item.event.duration)
                await self._apply(m.TakeScreen())
            elif isinstance(item.event, _Resume):
                self._clear_pauses()
            else:
                await self._apply(item.event)
            await self._apply_due()
        finally:
            if item.ack is not None and not item.ack.done():
                item.ack.set_result(None)

    def _stale(self, item: _Queued) -> bool:
        return not self._driver.is_current(item.generation, item.source_generation)

    def _clear_pauses(self) -> None:
        p = self._persisted
        if p.skip_until is None and not p.suppressions:
            return
        _LOGGER.info("resumed: cleared skip and %d suppression(s)", len(p.suppressions))
        self._persisted = replace(p, suppressions=(), skip_until=None)
        self._dirty = True

    def _set_manual(self, source_id: str, duration: timedelta) -> None:
        """A new Play now, or a longer one when the same source is already starting or playing."""
        now = self._clock.now()
        until = now + duration
        playing = self._playing()
        same = (self._manual is not None and self._manual.source_id == source_id and playing is not None
                and playing.rule_id == MANUAL and isinstance(self._state, (m.Starting, m.Playing)))
        self._manual = replace(self._manual, until=max(self._manual.until, until)) if same else Manual(source_id, now, until)
        if not isinstance(self._state, m.Halted):
            self._error = self._error_at = None

    async def _apply(self, event: Any) -> None:
        old = self._state
        now = self._clock.now()
        self._note(event)
        self._record_show_end(old, event, now)
        ctx = m.Context(now=now, retry=self._settings().retry)
        self._state, actions = m.transition(old, event, ctx)
        if type(old) is not type(self._state):
            _LOGGER.info("%s -> %s on %s", _STATE_NAMES[type(old)], _STATE_NAMES[type(self._state)],
                         type(event).__name__)
        for action in actions:
            await self._execute(action, now)
        if self._dirty:
            self._persist()

    def _record_show_end(self, old: m.State, event: Any, now: datetime) -> None:
        reason = m.show_end_reason(old, event)
        if reason is not None and isinstance(old, m.ACTIVE):
            show = LastShow(now, reason.value, old.desired.rule_id, old.desired.source_id)
            self._persisted = replace(self._persisted, last_show=show)
            self._dirty = True

    def _note(self, event: Any) -> None:
        if isinstance(event, m.SessionEnded):
            self._last_end_reason = event.reason.value
            _LOGGER.info("session ended: %s", event.reason.value)
        elif isinstance(event, m.StartFailed):
            _LOGGER.info("start failed: %s", event.kind.value)
            if event.kind is m.StartFailure.BUSY:
                self._last_end_reason = EndReason.TAKEN_OVER.value
            elif event.kind is m.StartFailure.RECEIVER_STOPPED:
                self._last_end_reason = EndReason.RECEIVER_STOPPED.value
        elif isinstance(event, (m.SessionStarted, m.SourceReady)):
            self._session_started_at = self._clock.now()
        elif isinstance(event, m.SourceFailed):
            _LOGGER.info("source failed: %s", redact_urls(event.detail))
        elif isinstance(event, m.DesiredChanged) and event.desired is not None:
            _LOGGER.info("desired: rule %s on source %s", event.desired.rule_id, event.desired.source_id)

    # ---- actions -----------------------------------------------------------------------

    async def _execute(self, action: Any, now: datetime) -> None:
        match action:
            case m.StartSession() | m.StopSession() | m.SwitchSource() | m.HoldSource():
                await self._driver.execute(action)
            case m.ScheduleRetry(delay=delay):
                _LOGGER.info("retrying in %.0f s", delay)
            case m.Suppress(desired=want, whole_rotation=whole):
                self._suppress(want, now, whole)
            case m.ClearScreen(desired=want):
                now = self._clock.now()  # closing the session took a moment, and changes may still be queued
                self._refresh(now)
                self._add_suppressions(screen_suppressions(want, self._inputs(), now))
            case m.ClearManual():
                self._manual = None
            case m.SetSkip():
                self._persisted = replace(self._persisted, skip_until=next_local_midnight(now, self._tz()))
                self._dirty = True
            case m.ReportError(message=message):
                self._error = redact_urls(message)
                self._error_at = now
                _LOGGER.error("halted: %s", redact_urls(message))

    def _suppress(self, want: Desired, now: datetime, whole_rotation: bool = False) -> None:
        inputs = self._inputs()
        found = (rotation_suppressions(want, inputs, now) if whole_rotation
                 else (suppression_for(want, inputs, now),))
        self._add_suppressions(tuple(r for r in found if r is not None))

    def _add_suppressions(self, records: tuple[Suppression, ...]) -> None:
        for record in records:
            _LOGGER.info("suppressed rule %s until %s", record.rule_id, record.expires_at.isoformat())
        if records:
            self._persisted = replace(self._persisted, suppressions=(*self._persisted.suppressions, *records))
            self._dirty = True

    def _persist(self) -> None:
        self._dirty = False
        try:
            self._store.save(self._persisted)
        except OSError as exc:
            _LOGGER.error("could not persist state: %s", exc)

    def _enqueue(self, event: Any, generation: int, source_generation: int | None) -> None:
        self._queue.put_nowait(_Queued(event, generation=generation, source_generation=source_generation))

    @staticmethod
    def _start_failure_event(exc: Exception) -> Any:
        if isinstance(exc, CredentialsRejected):
            return m.CredentialsRejected(str(exc))
        if isinstance(exc, ReceiverBusy):
            return m.StartFailed(m.StartFailure.BUSY)
        if isinstance(exc, DeviceUnreachable):
            return m.StartFailed(m.StartFailure.UNREACHABLE)
        if isinstance(exc, RegistrationFailed):
            return m.StartFailed(m.StartFailure.REGISTRATION)
        if isinstance(exc, NotPlaying):
            return m.StartFailed(m.StartFailure.NOT_PLAYING)
        if isinstance(exc, EndedDuringStart):
            if exc.reason is EndReason.TAKEN_OVER:
                return m.StartFailed(m.StartFailure.BUSY)
            if exc.reason is EndReason.RECEIVER_STOPPED:
                return m.StartFailed(m.StartFailure.RECEIVER_STOPPED)
        return m.StartFailed(m.StartFailure.ERROR)


def _receiver_status(state: m.State) -> str:
    if isinstance(state, m.Unconfigured):
        return "unconfigured"
    if isinstance(state, m.Suspended):
        return "setup"
    return "halted" if isinstance(state, m.Halted) else "ready"


def remux_params(source: Source) -> RemuxParams:
    """What the remuxer plays for a source: a card to render (Now Playing is one), or a composite of the
    stream (URL or camera entity) under its overlay. Every stream is composited, so the shared header
    can be drawn over it; one with no overlay card gets a header-only overlay."""
    if isinstance(source, (CardSource, NowPlayingSource)):
        return CardParams(source.id)
    return CompositeParams(source.id, source.url, source.camera_entity, source.crop, source.overlay is not None)
