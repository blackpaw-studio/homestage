"""Sender: plays a URL on the HomeView through the patched pyatv.

`Sender.play(url)` returns a `Session` once the receiver has accepted the play
queue. `Session.ended` resolves with an EndReason classified from the signals
the patched pyatv forwards (event channel, MediaRemote channel, socket losses).
`Session.stop()` cancels the play task (pyatv tears down on cancellation) and
closes the connection exactly once.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import os
import time
from collections.abc import Awaitable, Callable, Mapping, MutableMapping
from typing import Any, Protocol

from pyatv import exceptions as pyatv_exc
from pyatv.protocols.raop.protocols.mr_register import MrRegistrationError, settle_delay
from pyatv.protocols.raop.protocols.observer import PLAYBACK_OBSERVER

from director.config import Credentials, DeviceConfig, validate_client_name
from director.end_reason import (
    SOURCE_GRACE_S,
    EndReason,
    SourceFailed,
    MrNowPlaying,
    ReceiverState,
    Signal,
    TransportLost,
    Unknown,
    classify,
    is_busy,
    is_pause_report,
    is_play_confirmation,
    is_terminal,
    parse_event_body,
    paused_at_last_report,
)
from director.pause_recovery import PauseRecovery
from director.redact import redact_urls

_LOGGER = logging.getLogger(__name__)

MR_REGISTER_ENV = "AIRPLAY_MR_REGISTER"
STOP_TIMEOUT_S = 10.0  # wait this long for pyatv teardown before closing anyway
START_TIMEOUT_S = 60.0  # connect + registration + play queue
BUSY_SETTLE_S = 1.5  # wait this long for the receiver's now-playing state
# The HomeView sometimes accepts a session and stays Paused.
# Good starts report Playing within about 3.3 s of setRate, and a resend rarely helps, so fail
# early: a new session is what works. Both count from setRate, never from the start of the source.
PLAY_RESEND_S = 4.0  # not Playing by now: send setRate once more
PLAY_FAIL_S = 8.0  # still not Playing: NotPlaying
SCAN_TIMEOUT_S = 5
_MAX_DETAIL = 200


class SenderError(Exception):
    """Base for failures to start playback."""


class CredentialsRejected(SenderError):
    pass


class DeviceUnreachable(SenderError):
    pass


class RegistrationFailed(SenderError):
    pass


class ReceiverBusy(SenderError):
    """Another sender's content is playing; we must not take over."""


class PlaybackFailed(SenderError):
    pass


class NotPlaying(SenderError):
    """Accepted, but the receiver never reported Playing, even after a setRate resend."""


class EndedDuringStart(SenderError):
    """The session ended before playback was confirmed."""

    def __init__(self, reason: EndReason) -> None:
        super().__init__(f"session ended before play was confirmed: {reason.value}")
        self.reason = reason


class SenderConfigError(RuntimeError):
    pass


class StreamLike(Protocol):
    async def play_url(self, url: str) -> None: ...


class AppleTVLike(Protocol):
    stream: StreamLike

    def close(self) -> Any: ...


ConnectFn = Callable[[DeviceConfig, Credentials], Awaitable[AppleTVLike]]
Sleep = Callable[[float], Awaitable[None]]


ScanFn = Callable[..., Awaitable[list[Any]]]
PyatvConnectFn = Callable[..., Awaitable[Any]]


def manual_device_config(device: DeviceConfig) -> Any:
    """A pyatv device config built from the stored AirPlay service record (no scan)."""
    from ipaddress import ip_address

    from pyatv.conf import AppleTV, ManualService
    from pyatv.const import PairingRequirement, Protocol as AtvProtocol

    svc = device.airplay_service
    assert svc is not None
    config = AppleTV(ip_address(device.ip), svc.name)
    config.add_service(ManualService(
        svc.identifier, AtvProtocol.AirPlay, svc.port, dict(svc.properties),
        pairing_requirement=PairingRequirement.Mandatory,
    ))
    return config


CLIENT_NAME_ENV = "AIRPLAY_CLIENT_NAME"  # read by the patched pyatv


def make_pyatv_connect(
    scan: ScanFn | None = None,
    connect: PyatvConnectFn | None = None,
    environ: MutableMapping[str, str] | None = None,
) -> ConnectFn:
    """Connect over AirPlay: from the stored service record if configured, else by scan."""

    async def pyatv_connect(device: DeviceConfig, credentials: Credentials) -> AppleTVLike:
        import pyatv
        from pyatv.const import Protocol as AtvProtocol

        (os.environ if environ is None else environ)[CLIENT_NAME_ENV] = validate_client_name(device.client_name)
        loop = asyncio.get_running_loop()
        if device.airplay_service is not None:
            config = manual_device_config(device)
        else:
            configs = await (scan or pyatv.scan)(loop, hosts=[device.ip], timeout=SCAN_TIMEOUT_S)
            if not configs:
                raise DeviceUnreachable(f"no device answered at {device.ip}")
            config = configs[0]
            if device.identifier and device.identifier not in config.all_identifiers:
                raise DeviceUnreachable(f"device at {device.ip} is not {device.identifier}")
        config.set_credentials(AtvProtocol.AirPlay, credentials.reveal())
        return await (connect or pyatv.connect)(config, loop, protocol=AtvProtocol.AirPlay)

    return pyatv_connect


pyatv_connect = make_pyatv_connect()


def _redact(text: str, secret: str) -> str:
    return text.replace(secret, "<redacted>")[:_MAX_DETAIL] if secret else text[:_MAX_DETAIL]


def map_start_error(exc: BaseException, secret: str) -> SenderError:
    """Translate a connect/play exception into a SenderError without leaking creds."""
    if isinstance(exc, SenderError):
        return exc
    name = type(exc).__name__
    if isinstance(exc, pyatv_exc.InvalidCredentialsError):
        return CredentialsRejected(f"credentials are invalid ({name})")
    if isinstance(exc, pyatv_exc.AuthenticationError):
        # The player raises AuthenticationError("status code: N") for any 4xx/5xx
        # on the play queue; only pair-verify failures mean the creds are bad.
        if str(exc).startswith("status code"):
            return PlaybackFailed(f"receiver refused playback: {_redact(str(exc), secret)}")
        return CredentialsRejected(f"pair-verify rejected the credentials ({name})")
    if isinstance(exc, MrRegistrationError):
        return RegistrationFailed(f"MediaRemote registration failed: {_redact(str(exc), secret)}")
    if isinstance(
        exc,
        (OSError, asyncio.TimeoutError, pyatv_exc.ConnectionFailedError,
         pyatv_exc.ConnectionLostError, pyatv_exc.NoServiceError),
    ):
        return DeviceUnreachable(f"{name}: {_redact(str(exc), secret)}")
    return PlaybackFailed(f"{name}: {_redact(str(exc), secret)}")


class _Observer:
    """PlaybackObserver for one session: turns pyatv callbacks into Signals."""

    def __init__(self, on_signal: Callable[[Signal], None], monotonic: Callable[[], float],
                 busy_settle_s: float) -> None:
        self._on_signal = on_signal
        self._now = monotonic
        self._busy_settle_s = busy_settle_s
        self.signals: list[Signal] = []
        self.playing = asyncio.Event()
        self.play_confirmed = asyncio.Event()
        self.rate_control: Callable[[float], Awaitable[int]] | None = None
        self._state_reported = asyncio.Event()
        # Set once our play queue is about to be inserted: Playing reports from then
        # on are ours. MR reports only on change, so one that lands before
        # on_playing (in the setRate-response gap) must still count.
        self._armed = False

    def _add(self, signal: Signal) -> None:
        self.signals.append(signal)
        self._on_signal(signal)

    def on_event_body(self, body: bytes) -> None:
        self._add(parse_event_body(body, at=self._now()))

    def on_now_playing(self, bundle_id: str | None, state: str | None) -> None:
        if state is not None:
            self._state_reported.set()
        signal = MrNowPlaying(bundle_id, state, at=self._now())
        if self._armed and is_play_confirmation(signal):
            self.play_confirmed.set()
        self._add(signal)

    def on_channel_lost(self, channel: str, exc: BaseException | None) -> None:
        self._add(TransportLost(channel, at=self._now()))

    def on_source_failed(self, detail: str, terminal: bool = True) -> None:
        self._add(SourceFailed(detail, at=self._now(), terminal=terminal))

    async def before_play(self) -> None:
        if not self._state_reported.is_set() and self._busy_settle_s > 0:
            try:
                await asyncio.wait_for(self._state_reported.wait(), self._busy_settle_s)
            except asyncio.TimeoutError:
                pass
        if is_busy(self.signals):
            raise ReceiverBusy("another sender is playing on the receiver")
        self._armed = True

    def on_url_setup(self, settle_s: float, since_registration_s: float, since_now_playing_s: float) -> None:
        # Logged here because pyatv's own loggers are kept at WARNING.
        _LOGGER.info("URL SETUP answered: settle=%.0fms after_registration=%.0fms after_now_playing_info=%.0fms",
                     settle_s * 1000, since_registration_s * 1000, since_now_playing_s * 1000)

    def on_rate_control(self, set_rate: Callable[[float], Awaitable[int]]) -> None:
        self.rate_control = set_rate

    def on_playing(self) -> None:
        self.playing.set()


class Session:
    """One playback on the receiver. Created by Sender.play."""

    def __init__(self, atv: AppleTVLike, monotonic: Callable[[], float], busy_settle_s: float,
                 stop_timeout_s: float, sleep: Sleep = asyncio.sleep,
                 source_grace_s: float = SOURCE_GRACE_S) -> None:
        self._atv = atv
        self._monotonic = monotonic
        self._stop_timeout_s = stop_timeout_s
        self._sleep = sleep
        self._source_grace_s = source_grace_s
        self._grace_task: asyncio.Task | None = None
        self._observer = _Observer(self._on_signal, monotonic, busy_settle_s)
        self._recovery = PauseRecovery(sleep, monotonic, self._ask_to_play, self._report_hold, self._end_paused)
        self._on_hold: Callable[[bool], None] | None = None
        self._task: asyncio.Task | None = None
        self._resend_task: asyncio.Task | None = None  # the start's setRate resend
        self._started = False
        self._confirmed = False  # play confirmed: from here on a pause is worth recovering
        self._stopping = False
        self._closed = False
        self.ended: asyncio.Future[EndReason] = asyncio.get_running_loop().create_future()

    async def _start(self, url: str, timeout_s: float) -> None:
        ctx = contextvars.copy_context()
        ctx.run(PLAYBACK_OBSERVER.set, self._observer)
        self._task = asyncio.create_task(self._atv.stream.play_url(url), context=ctx)
        playing = asyncio.create_task(self._observer.playing.wait())
        try:
            await asyncio.wait({self._task, playing}, timeout=timeout_s,
                               return_when=asyncio.FIRST_COMPLETED)
        finally:
            playing.cancel()
        if self._observer.playing.is_set() and not self._task.done():
            self._started = True
            self._task.add_done_callback(self._on_task_done)
            await self._confirm_playing()
            self._arm_recovery()
            return
        if not self._task.done():
            raise DeviceUnreachable(f"playback did not start within {timeout_s:.0f} s")
        if self._task.cancelled():
            raise PlaybackFailed("play task was cancelled")
        exc = self._task.exception()
        if exc is not None:
            raise exc
        raise PlaybackFailed("play_url returned without playing")

    def _arm_recovery(self) -> None:
        self._confirmed = True
        # A pause that followed Playing before now was not acted on, and won't be repeated.
        if paused_at_last_report(self._observer.signals):
            self._recovery.on_paused()

    async def _confirm_playing(self) -> None:
        """Watchdog: wait for MR state=Playing; resend setRate once; else NotPlaying."""
        started_at = self._monotonic()  # setRate was just accepted
        for wait_s in (PLAY_RESEND_S, PLAY_FAIL_S - PLAY_RESEND_S):
            outcome = await self._wait_for_confirmation(wait_s)
            if outcome == "ended":
                raise EndedDuringStart(self.ended.result())
            if outcome == "confirmed":
                _LOGGER.info("play confirmed after %.1f s", self._monotonic() - started_at)
                return
            if self._resend_task is None:
                # In the background, so a slow reply can't delay the failure. Playing leaves it to
                # finish: cancelling a request mid-flight could match its reply to the next one.
                self._resend_task = asyncio.create_task(self._resend_rate(wait_s))
        _LOGGER.warning("not playing after resend (%.0f s)", self._monotonic() - started_at)
        raise NotPlaying("receiver accepted the session but never reported Playing")

    async def _wait_for_confirmation(self, seconds: float) -> str:
        confirmed = asyncio.create_task(self._observer.play_confirmed.wait())
        timer = asyncio.create_task(self._sleep(seconds))
        try:
            await asyncio.wait({confirmed, timer, self.ended}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            confirmed.cancel()
            timer.cancel()
        if self._grace_task is not None and not self._observer.play_confirmed.is_set():
            # The receiver has closed on us: its grace decides why. Don't resend or call it NotPlaying.
            await asyncio.wait({self.ended})
        if self.ended.done() and not self.ended.cancelled():
            return "ended"
        return "confirmed" if self._observer.play_confirmed.is_set() else "timeout"

    async def _resend_rate(self, waited_s: float) -> None:
        set_rate = self._observer.rate_control
        if set_rate is None:
            _LOGGER.warning("not Playing after %.0f s and no setRate hook to resend", waited_s)
            return
        try:
            code = await set_rate(1.0)
        except Exception as exc:  # noqa: BLE001 - the second wait decides
            _LOGGER.warning("setRate resend failed: %s", type(exc).__name__)
            return
        _LOGGER.info("not Playing after %.0f s; re-sent setRate -> %s", waited_s, code)

    async def _ask_to_play(self) -> int | None:
        """Send play to a paused session. The reply code, or None without a setRate hook."""
        set_rate = self._observer.rate_control
        return None if set_rate is None else await set_rate(1.0)

    def watch_hold(self, on_change: Callable[[bool], None]) -> None:
        """Call `on_change(True)` when the session is held: paused, with the HomeView in use by something else.
        `on_change(False)` follows if it plays again; otherwise the hold lasts until the session ends."""
        self._on_hold = on_change

    def _report_hold(self, held: bool) -> None:
        if self._on_hold is not None:
            self._on_hold(held)

    def report_source_failure(self, detail: str, terminal: bool = True) -> None:
        """Our remuxer failed. Wins over a receiver-side close within the grace. With
        `terminal=False` the session stays open (the director splices in a hold card)."""
        self._observer.on_source_failed(detail, terminal)

    def _on_signal(self, signal: Signal) -> None:
        if not self._started or self._stopping or self.ended.done():
            return
        if isinstance(signal, SourceFailed) and self._grace_task is not None:
            # A receiver-side close is pending and our source failed inside its grace: ours.
            self._end(EndReason.CONNECTION_LOST)
            return
        if isinstance(signal, ReceiverState):
            self._recovery.on_receiver_state(signal.state)
        if is_play_confirmation(signal):
            self._recovery.on_playing()
        elif self._confirmed and is_pause_report(signal, self._observer.signals):
            self._recovery.on_paused()
        if not is_terminal(signal):
            return
        if isinstance(signal, TransportLost):
            # A receiver-side close: hold briefly so a near-simultaneous source
            # failure (ours, retryable) can still be counted.
            if self._grace_task is None:
                self._recovery.cancel()
                self._grace_task = asyncio.create_task(self._end_after_grace())
            return
        self._end(classify(self._observer.signals))

    async def _end_after_grace(self) -> None:
        await self._sleep(self._source_grace_s)
        if self._stopping or self.ended.done():
            return
        signals = self._observer.signals
        last_terminal = max(i for i, s in enumerate(signals) if is_terminal(s))
        self._end(classify(signals[: last_terminal + 1]))

    def _on_task_done(self, task: asyncio.Task) -> None:
        if self._stopping or self.ended.done():
            return
        exc = None if task.cancelled() else task.exception()
        detail = "play task cancelled" if task.cancelled() else f"play task ended: {type(exc).__name__}"
        self._observer.signals.append(Unknown(detail))
        if self._grace_task is not None:
            # A receiver-side close is pending; the play task dying is its
            # consequence. Let the grace decide (source failure or receiver_stopped).
            return
        self._end(classify(self._observer.signals))

    def _end(self, reason: EndReason) -> None:
        _LOGGER.info("session ended: %s", reason.value)
        self.ended.set_result(reason)
        self._cancel_grace()
        self._recovery.cancel()

    def _end_paused(self, reason: EndReason) -> None:
        """The HomeView is free again, or the pause won't end: end, so the director starts a new session."""
        if not (self._stopping or self.ended.done()):
            self._end(reason)

    def _cancel_grace(self) -> None:
        task, self._grace_task = self._grace_task, None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    async def stop(self) -> None:
        """Cancel playback, wait for pyatv teardown (bounded), close the connection."""
        if self._closed:
            return
        self._stopping = True
        self._recovery.cancel()
        self._cancel_grace()
        if self._resend_task is not None:
            self._resend_task.cancel()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            done, _ = await asyncio.wait({self._task}, timeout=self._stop_timeout_s)
            if not done:
                _LOGGER.warning("pyatv teardown did not finish within %.0f s", self._stop_timeout_s)
        await self._close()
        if not self.ended.done():
            self.ended.cancel()

    async def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        pending = self._atv.close()
        if pending:
            await asyncio.wait(pending, timeout=self._stop_timeout_s)


def ensure_mr_register(environ: MutableMapping[str, str] | None = None) -> None:
    """Turn MediaRemote registration on unless the operator set it explicitly (an explicit 0 stays a hard error)."""
    (os.environ if environ is None else environ).setdefault(MR_REGISTER_ENV, "1")


def check_environment(environ: Mapping[str, str] | None = None) -> None:
    """Raise SenderConfigError unless MediaRemote registration is on (the patched pyatv needs it) and the
    settle delay after it is usable."""
    environ = os.environ if environ is None else environ
    if environ.get(MR_REGISTER_ENV) != "1":
        raise SenderConfigError(
            f"{MR_REGISTER_ENV}=1 is required: without MediaRemote registration "
            "the HomeView plays audio over a black screen"
        )
    try:
        settle_delay(environ)
    except ValueError as exc:
        raise SenderConfigError(str(exc)) from None


class Sender:
    """Starts sessions on one device with one set of credentials."""

    def __init__(
        self,
        device: DeviceConfig,
        credentials: Credentials,
        connect: ConnectFn = pyatv_connect,
        environ: Mapping[str, str] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        busy_settle_s: float = BUSY_SETTLE_S,
        stop_timeout_s: float = STOP_TIMEOUT_S,
        start_timeout_s: float = START_TIMEOUT_S,
        sleep: Sleep = asyncio.sleep,
        source_grace_s: float = SOURCE_GRACE_S,
    ) -> None:
        check_environment(environ)
        self._device = device
        self._credentials = credentials
        self._connect = connect
        self._monotonic = monotonic
        self._busy_settle_s = busy_settle_s
        self._stop_timeout_s = stop_timeout_s
        self._start_timeout_s = start_timeout_s
        self._sleep = sleep
        self._source_grace_s = source_grace_s

    async def play(self, url: str) -> Session:
        secret = self._credentials.reveal()
        try:
            atv = await self._connect(self._device, self._credentials)
        except Exception as exc:  # noqa: BLE001 - mapped to a typed error
            raise self._log_failure(map_start_error(exc, secret)) from None
        session = Session(atv, self._monotonic, self._busy_settle_s, self._stop_timeout_s,
                          self._sleep, self._source_grace_s)
        try:
            await session._start(url, self._start_timeout_s)
        except asyncio.CancelledError:
            await session.stop()
            raise
        except Exception as exc:  # noqa: BLE001 - mapped to a typed error
            await session.stop()
            raise self._log_failure(map_start_error(exc, secret)) from None
        _LOGGER.info("playing on %s", self._device.ip)
        return session

    @staticmethod
    def _log_failure(error: SenderError) -> SenderError:
        _LOGGER.warning("start failed: %s: %s", type(error).__name__, redact_urls(str(error)))
        return error
