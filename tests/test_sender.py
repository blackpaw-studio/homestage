"""Sender: the boundary to the patched pyatv. pyatv's connect/facade are faked."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest
from pyatv import exceptions as pyatv_exc
from pyatv.protocols.raop.protocols.mr_register import MrRegistrationError

from director.config import Credentials, DeviceConfig
from director.end_reason import EndReason
from tests.fakes import FakeAtv, FakeStream
from director.sender import (
    CredentialsRejected,
    DeviceUnreachable,
    PlaybackFailed,
    ReceiverBusy,
    RegistrationFailed,
    Sender,
    SenderConfigError,
)

SENTINEL = "SENTINEL-SECRET-41d2"
DEVICE = DeviceConfig(ip="192.168.1.50")
URL = "http://192.168.1.10:8765/index.m3u8"
MR_ON = {"AIRPLAY_MR_REGISTER": "1"}


def connect_returning(atv: FakeAtv):
    async def connect(device, credentials):
        assert credentials.reveal() == SENTINEL
        return atv

    return connect


def connect_raising(exc: BaseException):
    async def connect(device, credentials):
        raise exc

    return connect


def sender(connect, **kw) -> Sender:
    kw.setdefault("environ", MR_ON)
    kw.setdefault("busy_settle_s", 0)
    kw.setdefault("source_grace_s", 0)
    return Sender(DEVICE, Credentials(SENTINEL), connect=connect, **kw)


def test_refuses_to_construct_without_mr_register_flag():
    with pytest.raises(SenderConfigError):
        sender(connect_raising(OSError()), environ={})


def test_refuses_a_settle_delay_that_makes_no_sense():
    with pytest.raises(SenderConfigError, match="AIRPLAY_MR_SETTLE_S"):
        sender(connect_raising(OSError()), environ={**MR_ON, "AIRPLAY_MR_SETTLE_S": "soon"})


async def test_the_start_logs_the_settle_delay_and_the_time_to_url_setup_on_one_line(caplog):
    caplog.set_level(logging.INFO)
    stream = FakeStream()

    async def play_url(url):
        from pyatv.protocols.raop.protocols.observer import PLAYBACK_OBSERVER

        stream.observer = PLAYBACK_OBSERVER.get()
        stream.observer.on_url_setup(0.5, 0.531, 0.604)
        await FakeStream.play_url(stream, url)

    stream.play_url = play_url
    session, _, _ = await start(stream)
    lines = [r for r in caplog.records if "settle" in r.getMessage()]
    assert [(r.levelno, r.getMessage()) for r in lines] == [
        (logging.INFO, "URL SETUP answered: settle=500ms after_registration=531ms after_now_playing_info=604ms")]
    await session.stop()


async def test_a_settle_delay_that_outlasts_the_start_timeout_is_cut_off():
    """The settle runs inside play_url, so the overall start timeout covers it."""
    stream = FakeStream()

    async def play_url(url):
        try:
            await asyncio.Event().wait()  # still settling
        finally:
            stream.cancelled = True

    stream.play_url = play_url
    atv = FakeAtv(stream)
    with pytest.raises(DeviceUnreachable, match="did not start"):
        await sender(connect_returning(atv), start_timeout_s=0.01).play(URL)
    assert stream.cancelled and atv.closes == 1


@pytest.mark.parametrize(
    "exc",
    [pyatv_exc.AuthenticationError("proofs do not match"),
     pyatv_exc.InvalidCredentialsError(f"invalid credentials: {SENTINEL}")],
)
async def test_auth_error_is_credentials_rejected(exc):
    with pytest.raises(CredentialsRejected) as err:
        await sender(connect_raising(exc)).play(URL)
    assert SENTINEL not in str(err.value)


@pytest.mark.parametrize(
    "exc", [OSError("no route"), asyncio.TimeoutError(), pyatv_exc.ConnectionFailedError("x"),
            pyatv_exc.NoServiceError("no airplay")]
)
async def test_network_errors_are_device_unreachable(exc):
    with pytest.raises(DeviceUnreachable):
        await sender(connect_raising(exc)).play(URL)


@pytest.mark.parametrize(
    "fail, expected",
    [
        (MrRegistrationError("setMRInfo: 403"), RegistrationFailed),
        (pyatv_exc.AuthenticationError("status code: 403"), PlaybackFailed),
        (pyatv_exc.AuthenticationError("signature error"), CredentialsRejected),
        (ConnectionResetError("reset"), DeviceUnreachable),
        (RuntimeError("weird"), PlaybackFailed),
    ],
)
async def test_play_errors_map_and_tear_down_once(fail, expected):
    atv = FakeAtv(FakeStream(fail=fail))
    with pytest.raises(expected):
        await sender(connect_returning(atv)).play(URL)
    assert atv.closes == 1


async def test_play_returning_without_playing_is_playback_failed():
    stream = FakeStream()

    async def returns_immediately(url):
        return None

    stream.play_url = returns_immediately
    atv = FakeAtv(stream)
    with pytest.raises(PlaybackFailed):
        await sender(connect_returning(atv)).play(URL)
    assert atv.closes == 1


async def test_receiver_busy_aborts_before_play():
    atv = FakeAtv(FakeStream(foreign_playing=True))
    with pytest.raises(ReceiverBusy):
        await sender(connect_returning(atv)).play(URL)
    assert atv.closes == 1


async def test_busy_check_waits_for_late_state_report():
    stream = FakeStream()
    atv = FakeAtv(stream)
    task = asyncio.create_task(sender(connect_returning(atv), busy_settle_s=5).play(URL))
    for _ in range(50):
        await asyncio.sleep(0)
        if stream.observer is not None:
            break
    stream.observer.on_now_playing("com.apple.Music", "Playing")
    with pytest.raises(ReceiverBusy):
        await task


async def test_busy_check_proceeds_when_idle_state_reported():
    stream = FakeStream()
    atv = FakeAtv(stream)
    task = asyncio.create_task(sender(connect_returning(atv), busy_settle_s=5).play(URL))
    for _ in range(50):
        await asyncio.sleep(0)
        if stream.observer is not None:
            break
    stream.observer.on_now_playing("com.apple.TVAirPlay", "Paused")
    session = await asyncio.wait_for(task, 1)
    await session.stop()


async def start(stream: FakeStream | None = None):
    stream = stream or FakeStream()
    atv = FakeAtv(stream)
    session = await sender(connect_returning(atv)).play(URL)
    return session, stream, atv


def stopped_body() -> bytes:
    import plistlib

    data = plistlib.dumps({"type": "playbackState", "name": "stopped"}, fmt=plistlib.FMT_BINARY)
    return plistlib.dumps({"params": {"data": data}}, fmt=plistlib.FMT_BINARY)


@pytest.mark.parametrize(
    "feed, reason",
    [
        (lambda o: o.on_event_body(stopped_body()), EndReason.RECEIVER_STOPPED),
        (lambda o: o.on_now_playing("com.google.ios.youtube", "Playing"), EndReason.TAKEN_OVER),
        (lambda o: o.on_channel_lost("event", None), EndReason.RECEIVER_STOPPED),
        (lambda o: o.on_channel_lost("control", None), EndReason.RECEIVER_STOPPED),
        (lambda o: o.on_channel_lost("mr", None), EndReason.RECEIVER_STOPPED),
    ],
)
async def test_observer_signals_resolve_ended_with_classified_reason(feed, reason):
    session, stream, atv = await start()
    stream.observer.on_now_playing("com.apple.TVAirPlay", None)  # benign
    assert not session.ended.done()
    feed(stream.observer)
    assert await asyncio.wait_for(session.ended, 1) == reason
    await session.stop()
    assert atv.closes == 1


async def test_foreign_client_reporting_stopped_does_not_end_session():
    """Prod: the receiver's own Music app reported Stopped + content-item updates mid-playback."""
    session, stream, atv = await start()
    stream.observer.on_now_playing("com.apple.sonic.music", "Stopped")
    stream.observer.on_now_playing("com.apple.sonic.music", None)
    stream.observer.on_now_playing("com.apple.sonic.music", None)
    await asyncio.sleep(0)
    assert not session.ended.done()
    await session.stop()


async def test_play_task_dying_ends_session_as_error():
    session, stream, atv = await start()
    stream.finish.set_exception(RuntimeError("player crashed"))
    assert await asyncio.wait_for(session.ended, 1) == EndReason.ERROR
    await session.stop()
    assert atv.closes == 1


async def test_stop_cancels_play_task_and_closes_once():
    session, stream, atv = await start()
    await session.stop()
    await session.stop()  # idempotent
    assert stream.cancelled
    assert atv.closes == 1
    assert session.ended.cancelled()


async def test_signals_after_stop_are_ignored():
    session, stream, atv = await start()
    await session.stop()
    stream.observer.on_channel_lost("control", None)  # our own teardown closing sockets
    assert session.ended.cancelled()


async def test_stop_gives_up_on_stuck_teardown_and_still_closes():
    stream = FakeStream()
    session, stream, atv = await start(stream)

    async def stuck_play(url):  # never honours cancellation promptly
        while True:
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                continue

    # Swap in a stuck task to model a teardown that hangs.
    session._task.cancel()
    session._task = asyncio.create_task(stuck_play(URL))
    session._stop_timeout_s = 0.01
    await session.stop()
    assert atv.closes == 1
    session._task.cancel()


async def test_logs_never_contain_credentials(caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(CredentialsRejected):
        await sender(connect_raising(pyatv_exc.InvalidCredentialsError(f"bad: {SENTINEL}"))).play(URL)
    with pytest.raises(PlaybackFailed):
        await sender(connect_returning(FakeAtv(FakeStream(fail=RuntimeError(SENTINEL))))).play(URL)
    session, stream, atv = await start()
    stream.observer.on_channel_lost("event", None)
    await session.stop()
    assert SENTINEL not in caplog.text
    assert caplog.records  # the sender does log what happened


async def test_pair_verify_tlv_rejection_maps_to_credentials_rejected():
    """HTTP 200 + TLV Error=Authentication from the real pyatv verifier halts, not retries."""
    from pyatv.auth import hap_tlv8
    from pyatv.auth.hap_pairing import HapCredentials
    from pyatv.auth.hap_srp import SRPAuthHandler
    from pyatv.protocols.airplay.auth.hap import AirPlayHapPairVerifyProcedure
    from pyatv.support.http import HttpResponse

    class TlvRejectingHttp:
        async def post(self, path, body=None, headers=None):
            tlv = {hap_tlv8.TlvValue.SeqNo: b"\x02",
                   hap_tlv8.TlvValue.Error: bytes([hap_tlv8.ErrorCode.Authentication])}
            return HttpResponse("HTTP", "1.1", 200, "OK", {}, hap_tlv8.write_tlv(tlv))

    async def connect(device, credentials):
        creds = HapCredentials(b"\x01" * 32, b"\x02" * 32, b"\x03" * 32, b"\x04" * 36)
        await AirPlayHapPairVerifyProcedure(TlvRejectingHttp(), SRPAuthHandler(), creds).verify_credentials()

    with pytest.raises(CredentialsRejected):
        await sender(connect).play(URL)


class GateSleep:
    """Injected sleep for the source-failure grace: completes only when released."""

    def __init__(self) -> None:
        self.gate = asyncio.Event()
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)
        await self.gate.wait()


async def start_with_grace():
    stream, sleep = FakeStream(), GateSleep()
    atv = FakeAtv(stream)
    session = await sender(connect_returning(atv), sleep=sleep).play(URL)
    return session, stream, sleep


async def test_receiver_close_waits_for_source_grace_then_is_receiver_stopped():
    session, stream, sleep = await start_with_grace()
    stream.observer.on_channel_lost("control", None)
    await asyncio.sleep(0)
    assert sleep.calls and not session.ended.done()  # holding for a late source failure
    sleep.gate.set()
    assert await asyncio.wait_for(session.ended, 1) == EndReason.RECEIVER_STOPPED
    await session.stop()


async def test_source_failure_within_grace_of_receiver_close_wins():
    session, stream, sleep = await start_with_grace()
    stream.observer.on_channel_lost("event", None)
    await asyncio.sleep(0)
    session.report_source_failure("ffmpeg exited 1")
    assert await asyncio.wait_for(session.ended, 1) == EndReason.CONNECTION_LOST
    sleep.gate.set()
    await asyncio.sleep(0)
    assert session.ended.result() == EndReason.CONNECTION_LOST
    await session.stop()


async def test_source_failure_alone_is_connection_lost():
    session, stream, _ = await start_with_grace()
    session.report_source_failure("no new segment for 20 s")
    assert await asyncio.wait_for(session.ended, 1) == EndReason.CONNECTION_LOST
    await session.stop()


async def test_source_failure_after_stop_is_ignored():
    session, stream, _ = await start_with_grace()
    await session.stop()
    session.report_source_failure("late")
    assert session.ended.cancelled()


@pytest.mark.parametrize("exit_with", [ConnectionResetError("gone"), None])
async def test_play_task_exit_during_close_grace_keeps_receiver_stopped(exit_with):
    session, stream, sleep = await start_with_grace()
    stream.observer.on_channel_lost("control", None)
    await asyncio.sleep(0)
    if exit_with is None:
        stream.finish.set_result(None)
    else:
        stream.finish.set_exception(exit_with)
    for _ in range(5):
        await asyncio.sleep(0)
    assert not session.ended.done()  # still waiting out the grace
    sleep.gate.set()
    assert await asyncio.wait_for(session.ended, 1) == EndReason.RECEIVER_STOPPED
    await session.stop()


async def test_play_task_exit_then_source_failure_in_grace_is_connection_lost():
    session, stream, sleep = await start_with_grace()
    stream.observer.on_channel_lost("event", None)
    await asyncio.sleep(0)
    stream.finish.set_exception(ConnectionResetError("gone"))
    for _ in range(5):
        await asyncio.sleep(0)
    session.report_source_failure("ffmpeg exited 1")
    assert await asyncio.wait_for(session.ended, 1) == EndReason.CONNECTION_LOST
    await session.stop()


# ---- connecting: manual service record vs scan ----------------------------------------


async def test_manual_airplay_service_connects_without_scanning():
    from pyatv.const import Protocol as AtvProtocol

    from director.config import AirPlayServiceConfig
    from director.sender import make_pyatv_connect

    service = AirPlayServiceConfig(
        name="Living Room", identifier="AA:BB:CC:DD:EE:FF", port=7000,
        properties={"deviceid": "AA:BB:CC:DD:EE:FF", "features": "0x4A7FDE55,0x3C177BDE"},
    )
    device = DeviceConfig(ip="192.168.1.50", identifier="AA:BB:CC:DD:EE:FF", airplay_service=service)
    seen = {}

    async def scan(*args, **kwargs):
        raise AssertionError("scan must not be called with a manual service record")

    async def connect(config, loop, protocol=None, **kwargs):
        seen.update(config=config, protocol=protocol)
        return "atv"

    atv = await make_pyatv_connect(scan=scan, connect=connect)(device, Credentials(SENTINEL))
    assert atv == "atv"
    config = seen["config"]
    assert str(config.address) == "192.168.1.50"
    assert config.identifier == "AA:BB:CC:DD:EE:FF"
    airplay = config.get_service(AtvProtocol.AirPlay)
    assert airplay.port == 7000
    assert dict(airplay.properties) == service.properties
    assert airplay.credentials == SENTINEL
    assert seen["protocol"] == AtvProtocol.AirPlay


async def test_without_service_record_scans_by_ip():
    from director.sender import make_pyatv_connect

    calls = {}

    class Conf:
        all_identifiers = ["AA:BB:CC:DD:EE:FF"]

        def set_credentials(self, protocol, creds):
            calls["creds_set"] = True

    async def scan(loop, hosts=None, timeout=None, **kwargs):
        calls["hosts"] = hosts
        return [Conf()]

    async def connect(config, loop, protocol=None, **kwargs):
        calls["connected"] = config
        return "atv"

    await make_pyatv_connect(scan=scan, connect=connect)(DeviceConfig(ip="192.168.1.50"), Credentials(SENTINEL))
    assert calls["hosts"] == ["192.168.1.50"] and calls["creds_set"]


async def test_scan_finding_nothing_is_device_unreachable():
    from director.sender import make_pyatv_connect

    async def scan(*args, **kwargs):
        return []

    with pytest.raises(DeviceUnreachable):
        await make_pyatv_connect(scan=scan, connect=None)(DeviceConfig(ip="192.168.1.50"), Credentials(SENTINEL))


# ---- play watchdog: confirm MR state=Playing after setRate ----------------------------


async def start_watched(stream: FakeStream):
    from tests.fakes import FakeClock
    from datetime import datetime, timezone

    clock = FakeClock(datetime(2026, 12, 5, 21, 0, tzinfo=timezone.utc))
    atv = FakeAtv(stream)
    s = sender(connect_returning(atv), sleep=clock.sleep, monotonic=clock.monotonic, source_grace_s=3)
    task = asyncio.create_task(s.play(URL))
    for _ in range(50):
        await asyncio.sleep(0)
    return task, clock, atv


async def test_play_confirmed_fast_returns_session_without_resend(caplog):
    caplog.set_level(logging.INFO)
    stream = FakeStream(confirm=True)
    task, clock, atv = await start_watched(stream)
    session = await asyncio.wait_for(task, 1)
    assert stream.rate_calls == []
    assert "play confirmed after 0.0 s" in caplog.text
    await session.stop()


async def test_play_confirmed_after_one_set_rate_resend(caplog):
    caplog.set_level(logging.INFO)
    stream = FakeStream(confirm=False, confirm_on_resend=True)
    task, clock, atv = await start_watched(stream)
    await clock.advance(3.9)
    assert not task.done() and stream.rate_calls == []
    await clock.advance(0.1)
    session = await asyncio.wait_for(task, 1)
    assert stream.rate_calls == [1.0]
    assert "play confirmed after 4.0 s" in caplog.text
    await session.stop()


async def test_playing_late_in_the_wait_after_the_resend_is_confirmed():
    stream = FakeStream(confirm=False)
    task, clock, atv = await start_watched(stream)
    await clock.advance(7.9)
    stream.report_playing()
    session = await asyncio.wait_for(task, 1)
    assert stream.rate_calls == [1.0]
    await session.stop()


async def test_the_play_clock_starts_at_set_rate_not_at_the_start_of_the_session():
    """However long connecting and the play queue take, the receiver gets the full wait after setRate."""
    stream = FakeStream(confirm=False)
    queue_accepted = asyncio.Event()

    async def play_url(url):
        from pyatv.protocols.raop.protocols.observer import PLAYBACK_OBSERVER

        stream.observer = obs = PLAYBACK_OBSERVER.get()
        await obs.before_play()
        await queue_accepted.wait()
        obs.on_rate_control(stream.set_rate)
        obs.on_playing()
        await stream.finish

    stream.play_url = play_url
    task, clock, atv = await start_watched(stream)
    await clock.advance(30)
    assert stream.rate_calls == [] and not task.done()
    queue_accepted.set()
    await clock.advance(7.9)
    assert not task.done()
    stream.report_playing()
    session = await asyncio.wait_for(task, 1)
    await session.stop()


async def test_a_resend_that_never_answers_does_not_delay_the_failure():
    from director.sender import NotPlaying

    stream = FakeStream(confirm=False)
    task, clock, atv = await start_watched(stream)
    cancelled = []

    async def hanging_set_rate(rate):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(rate)
            raise

    stream.observer.on_rate_control(hanging_set_rate)
    await clock.advance(8)
    with pytest.raises(NotPlaying):
        await asyncio.wait_for(task, 1)
    assert cancelled == [1.0] and atv.closes == 1


async def test_playing_while_the_resend_is_in_flight_confirms_without_cancelling_the_request():
    stream = FakeStream(confirm=False)
    task, clock, atv = await start_watched(stream)
    reply, answered = asyncio.get_running_loop().create_future(), []

    async def slow_set_rate(rate):
        answered.append(await reply)
        return 200

    stream.observer.on_rate_control(slow_set_rate)
    await clock.advance(4)
    stream.report_playing()
    session = await asyncio.wait_for(task, 1)
    reply.set_result("ok")
    await clock.advance(1)
    assert answered == ["ok"]
    await session.stop()


async def test_never_playing_after_resend_is_not_playing_and_tears_down(caplog):
    from director.sender import NotPlaying

    caplog.set_level(logging.INFO)
    stream = FakeStream(confirm=False)
    task, clock, atv = await start_watched(stream)
    await clock.advance(4)
    assert stream.rate_calls == [1.0] and not task.done()
    await clock.advance(3.9)
    assert not task.done()
    await clock.advance(0.1)
    with pytest.raises(NotPlaying):
        await task
    assert "not playing after resend" in caplog.text
    assert atv.closes == 1 and stream.cancelled


async def test_receiver_close_during_confirmation_is_receiver_stopped():
    from director.sender import EndedDuringStart

    stream = FakeStream(confirm=False)
    task, clock, atv = await start_watched(stream)
    await clock.advance(2)
    stream.observer.on_channel_lost("control", None)
    await clock.advance(3)  # source-failure grace passes
    with pytest.raises(EndedDuringStart) as err:
        await task
    assert err.value.reason == EndReason.RECEIVER_STOPPED
    assert stream.rate_calls == []
    assert atv.closes == 1


async def test_a_receiver_close_just_before_the_failure_is_due_is_not_a_not_playing_failure():
    """NotPlaying is retried within seconds; a receiver that closed on us must not be."""
    from director.sender import EndedDuringStart

    stream = FakeStream(confirm=False)
    task, clock, atv = await start_watched(stream)
    await clock.advance(7)
    stream.observer.on_channel_lost("control", None)  # its 3 s grace crosses the 8 s mark
    await clock.advance(1)
    assert not task.done()
    await clock.advance(2)
    with pytest.raises(EndedDuringStart) as err:
        await asyncio.wait_for(task, 1)
    assert err.value.reason == EndReason.RECEIVER_STOPPED and atv.closes == 1


async def test_paused_state_does_not_confirm():
    stream = FakeStream(confirm=False)
    task, clock, atv = await start_watched(stream)
    stream.observer.on_now_playing("com.apple.TVAirPlay", "Paused")
    await clock.advance(5)
    assert not task.done() and stream.rate_calls == [1.0]
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_playing_reported_before_on_playing_confirms_immediately(caplog):
    """MR reports Playing only on change; a report in the setRate-response gap must count."""
    caplog.set_level(logging.INFO)
    stream = FakeStream(confirm=False, confirm_early=True)
    task, clock, atv = await start_watched(stream)
    session = await asyncio.wait_for(task, 1)
    assert stream.rate_calls == []
    assert "play confirmed after 0.0 s" in caplog.text
    await session.stop()


async def test_playing_reported_before_before_play_does_not_confirm():
    """A Playing report from before our play queue (e.g. stale state) is not ours."""
    stream = FakeStream(confirm=False)

    async def play_url(url):
        from pyatv.protocols.raop.protocols.observer import PLAYBACK_OBSERVER

        stream.observer = obs = PLAYBACK_OBSERVER.get()
        obs.on_now_playing("com.apple.TVAirPlay", "Playing")  # before before_play
        await obs.before_play()
        obs.on_rate_control(stream.set_rate)
        obs.on_playing()
        await stream.finish

    stream.play_url = play_url
    task, clock, atv = await start_watched(stream)
    await clock.advance(4)
    assert stream.rate_calls == [1.0] and not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_connect_exports_the_configured_pairing_client_name_to_patched_pyatv():
    from director.sender import make_pyatv_connect

    async def scan(*args, **kwargs):
        return [SimpleNamespace(all_identifiers=[], set_credentials=lambda *a: None)]

    async def connect(config, loop, **kwargs):
        return "atv"

    env: dict[str, str] = {}
    await make_pyatv_connect(scan=scan, connect=connect, environ=env)(
        DeviceConfig(ip="192.168.1.50", client_name="Stage"), Credentials(SENTINEL))
    assert env == {"AIRPLAY_CLIENT_NAME": "Stage"}


async def test_connect_refuses_an_invalid_client_name_before_exporting_it():
    from director.sender import make_pyatv_connect

    device = DeviceConfig.model_construct(ip="192.168.1.50", client_name="Stage\r\nX-Evil: 1")
    env: dict[str, str] = {}
    with pytest.raises(ValueError, match="client_name"):
        await make_pyatv_connect(environ=env)(device, Credentials(SENTINEL))
    assert env == {}


# ---- non-terminal source failures (seamless switching) ---------------------------------------


async def test_a_non_terminal_source_failure_keeps_the_session_open():
    session, stream, _ = await start_with_grace()
    session.report_source_failure("ffmpeg exited 1", terminal=False)
    for _ in range(5):
        await asyncio.sleep(0)
    assert not session.ended.done()
    await session.stop()


async def test_a_receiver_close_after_a_non_terminal_source_failure_is_connection_lost():
    session, stream, sleep = await start_with_grace()
    session.report_source_failure("ffmpeg exited 1", terminal=False)
    stream.observer.on_channel_lost("event", None)
    await asyncio.sleep(0)
    sleep.gate.set()
    assert await asyncio.wait_for(session.ended, 1) == EndReason.CONNECTION_LOST
    await session.stop()


async def test_a_non_terminal_source_failure_during_the_close_grace_is_connection_lost():
    session, stream, sleep = await start_with_grace()
    stream.observer.on_channel_lost("event", None)
    await asyncio.sleep(0)
    session.report_source_failure("ffmpeg exited 1", terminal=False)
    sleep.gate.set()
    assert await asyncio.wait_for(session.ended, 1) == EndReason.CONNECTION_LOST
    await session.stop()
