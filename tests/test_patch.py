"""Behaviour of the local pyatv patch, against the installed (patched) pyatv.

No device and no network: RTSP sessions and channels are fakes at pyatv's
own seams. The timing server binds a UDP socket on 127.0.0.1 only.
"""

from __future__ import annotations

import asyncio
import contextvars
import plistlib
from types import SimpleNamespace

import pytest
from pyatv.protocols.airplay import channels as channels_mod
from pyatv.protocols.airplay import player as player_mod
from pyatv.protocols.mrp import messages, protobuf
from pyatv.protocols.raop.protocols import StreamContext
from pyatv.protocols.raop.protocols import airplayv2 as v2_mod
from pyatv.protocols.raop.protocols import mr_register
from pyatv.protocols.raop.protocols.observer import PLAYBACK_OBSERVER
from pyatv.support.http import HttpConnection, HttpResponse

OK = 200


def response(code: int = OK, body: dict | None = None) -> HttpResponse:
    raw = plistlib.dumps(body, fmt=plistlib.FMT_BINARY) if body is not None else b""
    return HttpResponse("RTSP", "1.0", code, "OK" if code == OK else "Forbidden", {}, raw)


class FakeRtsp:
    """Records RTSP traffic; `fail` maps a command type/method to a status code."""

    def __init__(self, fail: dict[str, int] | None = None, data_port: bool = True) -> None:
        self.fail = fail or {}
        self.data_port = data_port
        self.sent: list[str] = []
        self.connection = SimpleNamespace(remote_ip="127.0.0.1", local_ip="127.0.0.1")

    async def exchange(self, method, uri=None, body=None, allow_error=False, **_kw):
        name = method
        if isinstance(body, dict) and "type" in body:
            name = body["type"]
        elif isinstance(body, dict) and "params" in body:
            name = plistlib.loads(body["params"]["data"])["type"]
        self.sent.append(name)
        return response(self.fail.get(name, OK))

    async def setup(self, body=None, **_kw):
        stream = body["streams"][0]
        self.sent.append(f"SETUP controlType={stream['controlType']}")
        reply = {"type": 130, "streamID": stream["controlType"]}
        if stream["controlType"] == 2 and self.data_port:
            reply["dataPort"] = 4242
        return response(OK, {"streams": [reply]})

    async def info(self):
        return {"name": "Living Room", "model": "HomeAccessory17,1"}

    async def record(self):
        self.sent.append("RECORD")


class FakeTransport:
    def __init__(self) -> None:
        self.closed = 0
        self.written: list[bytes] = []

    def close(self) -> None:
        self.closed += 1

    def write(self, data: bytes) -> None:
        self.written.append(data)

    def get_protocol(self):
        return self.protocol


class FakeChannel:
    def __init__(self, reply_device_info: bool) -> None:
        self.reply = reply_device_info
        self.listener = None
        self.sent: list[int] = []

    def send_protobuf(self, message) -> None:
        self.sent.append(message.type)
        if self.reply and message.type == protobuf.DEVICE_INFO_MESSAGE:
            self.listener.handle_protobuf(messages.create(protobuf.DEVICE_INFO_MESSAGE))


class RecordingObserver:
    def __init__(self, busy: bool = False) -> None:
        self.busy = busy
        self.events: list[tuple] = []

    def on_event_body(self, body) -> None:
        self.events.append(("event", body))

    def on_now_playing(self, bundle_id, state) -> None:
        self.events.append(("now_playing", bundle_id, state))

    def on_channel_lost(self, channel, exc) -> None:
        self.events.append(("lost", channel))

    async def before_play(self) -> None:
        self.events.append(("before_play",))
        if self.busy:
            raise RuntimeError("receiver busy")

    def on_playing(self) -> None:
        self.events.append(("playing",))


@pytest.fixture
def data_channel(monkeypatch):
    """Patch mr_register.setup_channel; returns the created (transport, channel)."""
    created: dict = {}

    def install(reply_device_info: bool = True):
        async def fake_setup_channel(*_args, **_kw):
            transport, channel = FakeTransport(), FakeChannel(reply_device_info)
            created.update(transport=transport, channel=channel)
            return transport, channel

        monkeypatch.setattr(mr_register, "setup_channel", fake_setup_channel)
        return created

    return install


def registration(rtsp: FakeRtsp, observer=None) -> mr_register.MediaRemoteRegistration:
    identity = mr_register.MrIdentity("Living Room", "HomeAccessory17,1", "PEER")
    return mr_register.MediaRemoteRegistration(rtsp, object(), identity, observer=observer)


PEER = {"ID": "PEER", "Addresses": ["127.0.0.1"]}
URL = "http://127.0.0.1:8765/index.m3u8"


# ---- (a) P2-2: MR registration failures raise ------------------------------------


async def test_successful_registration_sends_capture_order(data_channel):
    created = data_channel()
    rtsp = FakeRtsp()
    await registration(rtsp).run(URL, PEER)
    assert rtsp.sent[0] == "setMRInfo"
    assert rtsp.sent[-2:] == ["SETPEERSX", "updateMRPlaybackState"]
    assert created["transport"].closed == 0


async def test_non_2xx_on_set_mr_info_raises(data_channel):
    created = data_channel()
    with pytest.raises(mr_register.MrRegistrationError, match="setMRInfo"):
        await registration(FakeRtsp(fail={"setMRInfo": 403})).run(URL, PEER)
    assert created == {}  # failed before any data channel opened


@pytest.mark.parametrize("failing", ["updateMRNowPlayingInfo", "updateMRNowPlayingClient", "SETPEERSX"])
async def test_non_2xx_after_data_channel_raises_and_closes_transport(data_channel, failing):
    created = data_channel()
    reg = registration(FakeRtsp(fail={failing: 403}))
    with pytest.raises(mr_register.MrRegistrationError, match=failing):
        await reg.run(URL, PEER)
    assert created["transport"].closed == 1
    assert reg.transport is None


async def test_missing_data_port_raises(data_channel):
    created = data_channel()
    with pytest.raises(mr_register.MrRegistrationError, match="dataPort"):
        await registration(FakeRtsp(data_port=False)).run(URL, PEER)
    assert created == {}


async def test_device_info_timeout_raises_and_closes_transport(data_channel, monkeypatch):
    monkeypatch.setattr(mr_register, "DEVICE_INFO_TIMEOUT", 0.01)
    created = data_channel(reply_device_info=False)
    reg = registration(FakeRtsp())
    with pytest.raises(mr_register.MrRegistrationError, match="DEVICE_INFO"):
        await reg.run(URL, PEER)
    assert created["transport"].closed == 1


async def test_cancelled_registration_closes_transport(data_channel, monkeypatch):
    monkeypatch.setattr(mr_register, "DEVICE_INFO_TIMEOUT", 30)
    created = data_channel(reply_device_info=False)
    task = asyncio.create_task(registration(FakeRtsp()).run(URL, PEER))
    for _ in range(20):
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert created["transport"].closed == 1


# ---- (c) observer forwarding ---------------------------------------------------------


def test_mr_listener_forwards_now_playing_and_loss():
    observer = RecordingObserver()
    listener = mr_register._MrListener(observer)
    msg = messages.create(protobuf.SET_STATE_MESSAGE)
    inner = protobuf.extract_inner(msg)
    inner.playerPath.client.bundleIdentifier = "com.google.ios.youtube"
    inner.playbackState = protobuf.PlaybackState.Playing
    listener.handle_protobuf(msg)
    listener.handle_connection_lost(None)
    assert observer.events == [("now_playing", "com.google.ios.youtube", "Playing"), ("lost", "mr")]


def _event_request(body: bytes) -> bytes:
    head = (
        "POST /command RTSP/1.0\r\nCSeq: 1\r\nContent-Type: application/x-apple-binary-plist\r\n"
        f"Content-Length: {len(body)}\r\n\r\n"
    )
    return head.encode() + body


def _event_channel(observer=None) -> tuple[channels_mod.EventChannel, FakeTransport]:
    channel = channels_mod.EventChannel(b"\x01" * 32, b"\x02" * 32)
    transport = FakeTransport()
    channel.transport = transport
    channel.observer = observer
    return channel, transport


BODY = plistlib.dumps({"params": {"data": plistlib.dumps({"type": "playbackState", "name": "playing"})}},
                      fmt=plistlib.FMT_BINARY)


def test_event_channel_forwards_body_and_still_replies():
    observer = RecordingObserver()
    channel, transport = _event_channel(observer)
    channel.buffer = _event_request(BODY)
    channel.handle_received()
    assert observer.events == [("event", BODY)]
    assert len(transport.written) == 1
    channel.connection_lost(None)
    assert observer.events[-1] == ("lost", "event")


def test_event_channel_without_observer_is_unchanged():
    channel, transport = _event_channel()
    channel.buffer = _event_request(BODY)
    channel.handle_received()
    channel.connection_lost(None)
    assert len(transport.written) == 1


def test_control_connection_loss_is_forwarded():
    observer = RecordingObserver()
    conn = HttpConnection()
    conn.observer = observer
    conn.connection_lost(None)
    assert observer.events == [("lost", "control")]
    HttpConnection().connection_lost(None)  # no observer: no error


# ---- (b) P2-1: teardown on every exit path -------------------------------------------


class CountingTeardown:
    def __init__(self, protocol) -> None:
        self.count = 0
        original = protocol.teardown

        def teardown() -> None:
            self.count += 1
            original()

        protocol.teardown = teardown


def _airplayv2(rtsp: FakeRtsp) -> v2_mod.AirPlayV2:
    protocol = v2_mod.AirPlayV2(StreamContext(), rtsp)

    async def no_base(_port):
        protocol._verifier = object()

    protocol._setup_base = no_base
    return protocol


async def test_cancelling_play_url_mid_flight_tears_down_once():
    protocol = _airplayv2(FakeRtsp())
    started = asyncio.Event()

    async def blocking_base(_port):
        started.set()
        await asyncio.Event().wait()

    protocol._setup_base = blocking_base
    counter = CountingTeardown(protocol)
    task = asyncio.create_task(protocol.play_url(0, URL))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert counter.count == 1


async def test_play_url_error_tears_down_once_and_closes_channels():
    protocol = _airplayv2(FakeRtsp())
    event_transport, mr = FakeTransport(), SimpleNamespace(closed=0)
    mr.close = lambda: setattr(mr, "closed", mr.closed + 1)

    async def failing_base(_port):
        protocol.event_channel = event_transport
        protocol._mr = mr
        raise ConnectionResetError("boom")

    protocol._setup_base = failing_base
    counter = CountingTeardown(protocol)
    with pytest.raises(ConnectionResetError):
        await protocol.play_url(0, URL)
    assert counter.count == 1
    assert event_transport.closed == 1 and mr.closed == 1


async def test_busy_observer_aborts_before_insert_play_queue_item(monkeypatch):
    monkeypatch.delenv("AIRPLAY_MR_REGISTER", raising=False)
    monkeypatch.delenv("AIRPLAY_DRY_RUN", raising=False)
    rtsp = FakeRtsp()
    protocol = _airplayv2(rtsp)
    counter = CountingTeardown(protocol)
    observer = RecordingObserver(busy=True)
    ctx = contextvars.copy_context()
    ctx.run(PLAYBACK_OBSERVER.set, observer)
    with pytest.raises(RuntimeError, match="busy"):
        await asyncio.create_task(protocol.play_url(0, URL), context=ctx)
    assert ("before_play",) in observer.events
    assert "insertPlayQueueItem" not in rtsp.sent
    assert counter.count == 1


async def test_play_url_without_observer_sends_play_queue(monkeypatch):
    monkeypatch.delenv("AIRPLAY_MR_REGISTER", raising=False)
    monkeypatch.delenv("AIRPLAY_DRY_RUN", raising=False)
    rtsp = FakeRtsp()
    resp = await _airplayv2(rtsp).play_url(0, URL)
    assert resp.code == OK
    assert rtsp.sent[-4:] == ["insertPlayQueueItem", "setProperty", "setProperty", "setRate"]


class FakeStreamProtocol:
    def __init__(self, block: bool = False) -> None:
        self.block = block
        self.teardowns = 0
        self.called = asyncio.Event()

    async def play_url(self, _port, _url, _position=0):
        self.called.set()
        if self.block:
            await asyncio.Event().wait()
        return response(OK)

    def teardown(self) -> None:
        self.teardowns += 1


def _player(stream: FakeStreamProtocol) -> player_mod.AirPlayPlayer:
    return player_mod.AirPlayPlayer(FakeRtsp(), stream)


async def test_player_cancel_mid_play_tears_down_once():
    stream = FakeStreamProtocol(block=True)
    task = asyncio.create_task(_player(stream).play_url(URL))
    await stream.called.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stream.teardowns == 1


async def test_player_with_observer_holds_until_cancelled_without_polling(monkeypatch):
    monkeypatch.setenv("AIRPLAY_HOLD_S", "0.01")  # must be ignored when an observer is set
    stream = FakeStreamProtocol()
    observer = RecordingObserver()
    playing = asyncio.Event()
    observer.on_playing = lambda: playing.set()
    ctx = contextvars.copy_context()
    ctx.run(PLAYBACK_OBSERVER.set, observer)
    task = asyncio.create_task(_player(stream).play_url(URL), context=ctx)
    await playing.wait()
    for _ in range(10):
        await asyncio.sleep(0)
    assert not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stream.teardowns == 1


async def test_player_without_observer_keeps_hold_behaviour(monkeypatch):
    monkeypatch.setenv("AIRPLAY_HOLD_S", "7")
    slept: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds, *args):
        slept.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(player_mod.asyncio, "sleep", fake_sleep)
    stream = FakeStreamProtocol()
    await _player(stream).play_url(URL)
    assert 7.0 in slept
    assert stream.teardowns == 1


async def test_player_retry_after_500_tears_down_previous_attempt(monkeypatch):
    real_sleep = asyncio.sleep

    async def fast_sleep(_seconds, *args):
        await real_sleep(0)

    monkeypatch.setattr(player_mod.asyncio, "sleep", fast_sleep)
    monkeypatch.setenv("AIRPLAY_HOLD_S", "1")
    stream = FakeStreamProtocol()
    codes = iter([500, OK])
    teardowns_at_call: list[int] = []

    async def play_url(_port, _url, _position=0):
        teardowns_at_call.append(stream.teardowns)
        return response(next(codes))

    stream.play_url = play_url
    await _player(stream).play_url(URL)
    assert teardowns_at_call == [0, 1]  # the failed attempt was torn down before retrying
    assert stream.teardowns == 2


# ---- HAP pair-verify: explicit TLV errors ------------------------------------------


class FakeHapHttp:
    """Answers /pair-verify with HTTP 200 and the given TLV body."""

    def __init__(self, tlv: dict) -> None:
        self.tlv = tlv

    async def post(self, path, body=None, headers=None):
        from pyatv.auth import hap_tlv8

        return HttpResponse("HTTP", "1.1", OK, "OK", {}, hap_tlv8.write_tlv(self.tlv))


def _verifier(tlv: dict):
    from pyatv.auth.hap_pairing import HapCredentials
    from pyatv.auth.hap_srp import SRPAuthHandler
    from pyatv.protocols.airplay.auth.hap import AirPlayHapPairVerifyProcedure

    creds = HapCredentials(b"\x01" * 32, b"\x02" * 32, b"\x03" * 32, b"\x04" * 36)
    return AirPlayHapPairVerifyProcedure(FakeHapHttp(tlv), SRPAuthHandler(), creds)


async def test_pair_verify_tlv_authentication_error_raises_authentication_error():
    from pyatv import exceptions
    from pyatv.auth.hap_tlv8 import ErrorCode, TlvValue

    tlv = {TlvValue.SeqNo: b"\x02", TlvValue.Error: bytes([ErrorCode.Authentication])}
    with pytest.raises(exceptions.AuthenticationError) as err:
        await _verifier(tlv).verify_credentials()
    assert not str(err.value).startswith("status code")


@pytest.mark.parametrize("code", ["BackOff", "Unavailable", "Busy", "MaxPeers"])
async def test_pair_verify_transient_tlv_error_is_not_an_auth_error(code):
    from pyatv import exceptions
    from pyatv.auth.hap_tlv8 import ErrorCode, TlvValue

    tlv = {TlvValue.SeqNo: b"\x02", TlvValue.Error: bytes([ErrorCode[code]])}
    with pytest.raises(exceptions.ProtocolError) as err:
        await _verifier(tlv).verify_credentials()
    assert not isinstance(err.value, exceptions.AuthenticationError)


# ---- rate control hook (play watchdog) ------------------------------------------------


async def test_observer_gets_rate_control_after_play_queue_and_it_resends_set_rate(monkeypatch):
    monkeypatch.delenv("AIRPLAY_MR_REGISTER", raising=False)
    monkeypatch.delenv("AIRPLAY_DRY_RUN", raising=False)
    rtsp = FakeRtsp()
    protocol = _airplayv2(rtsp)
    observer = RecordingObserver()
    controls = []
    observer.on_rate_control = controls.append
    ctx = contextvars.copy_context()
    ctx.run(PLAYBACK_OBSERVER.set, observer)
    await asyncio.create_task(protocol.play_url(0, URL), context=ctx)
    assert len(controls) == 1 and rtsp.sent.count("setRate") == 1
    code = await controls[0](1.0)
    assert code == OK
    assert rtsp.sent.count("setRate") == 2


async def test_a_re_sent_set_rate_is_not_logged_as_a_warning(monkeypatch, caplog):
    """A held session sends one every 5 s, for hours; the sender logs what matters."""
    monkeypatch.delenv("AIRPLAY_MR_REGISTER", raising=False)
    monkeypatch.delenv("AIRPLAY_DRY_RUN", raising=False)
    observer = RecordingObserver()
    controls = []
    observer.on_rate_control = controls.append
    ctx = contextvars.copy_context()
    ctx.run(PLAYBACK_OBSERVER.set, observer)
    await asyncio.create_task(_airplayv2(FakeRtsp()).play_url(0, URL), context=ctx)
    assert "command setRate -> 200" in caplog.text  # the start's own commands still are
    caplog.clear()
    await controls[0](1.0)
    assert [r for r in caplog.records if r.levelname == "WARNING"] == []


async def test_no_rate_control_when_play_queue_is_refused(monkeypatch):
    monkeypatch.delenv("AIRPLAY_MR_REGISTER", raising=False)
    monkeypatch.delenv("AIRPLAY_DRY_RUN", raising=False)
    protocol = _airplayv2(FakeRtsp(fail={"insertPlayQueueItem": 500}))
    observer = RecordingObserver()
    controls = []
    observer.on_rate_control = controls.append
    ctx = contextvars.copy_context()
    ctx.run(PLAYBACK_OBSERVER.set, observer)
    await asyncio.create_task(protocol.play_url(0, URL), context=ctx)
    assert controls == []


async def test_observer_without_rate_control_hook_still_works(monkeypatch):
    monkeypatch.delenv("AIRPLAY_MR_REGISTER", raising=False)
    monkeypatch.delenv("AIRPLAY_DRY_RUN", raising=False)
    ctx = contextvars.copy_context()
    ctx.run(PLAYBACK_OBSERVER.set, RecordingObserver())
    resp = await asyncio.create_task(_airplayv2(FakeRtsp()).play_url(0, URL), context=ctx)
    assert resp.code == OK


# ---- settle delay between the now-playing registration and URL SETUP --------------------


class ManualTime:
    """Monotonic time that only moves when the settle delay sleeps."""

    def __init__(self, blocks: bool = False) -> None:
        self.now = 100.0
        self.slept: list[float] = []
        self.blocks = blocks
        self.sleeping = asyncio.Event()

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.sleeping.set()
        if self.blocks:
            await asyncio.Event().wait()
        self.now += seconds


class SetupObserver(RecordingObserver):
    def on_url_setup(self, settle_s, since_registration_s, since_now_playing_s) -> None:
        self.events.append(("url_setup", settle_s, since_registration_s, since_now_playing_s))


class TimedRtsp(FakeRtsp):
    """Each request takes `took` seconds of the manual time."""

    def __init__(self, time: ManualTime, took: float = 0.0) -> None:
        super().__init__()
        self.time = time
        self.took = took
        self.sent_at: dict[str, float] = {}

    def _tick(self) -> None:
        self.sent_at[self.sent[-1]] = self.time.now
        self.time.now += self.took

    async def exchange(self, *args, **kw):
        resp = await super().exchange(*args, **kw)
        self._tick()
        return resp

    async def setup(self, *args, **kw):
        resp = await super().setup(*args, **kw)
        self._tick()
        return resp


URL_SETUP = "SETUP controlType=1"


def registered_play(monkeypatch, data_channel, time: ManualTime, took: float = 0.0, settle: str | None = None):
    """(play task factory, rtsp, observer, protocol) for a start with the registration on."""
    data_channel()
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    monkeypatch.delenv("AIRPLAY_DRY_RUN", raising=False)
    monkeypatch.delenv("AIRPLAY_MR_SETTLE_S", raising=False)
    if settle is not None:
        monkeypatch.setenv("AIRPLAY_MR_SETTLE_S", settle)
    rtsp, observer = TimedRtsp(time, took), SetupObserver()
    protocol = _airplayv2(rtsp)
    protocol._sleep, protocol._monotonic = time.sleep, time.monotonic
    ctx = contextvars.copy_context()
    ctx.run(PLAYBACK_OBSERVER.set, observer)
    return (lambda: asyncio.create_task(protocol.play_url(0, URL), context=ctx)), rtsp, observer, protocol


async def test_url_setup_waits_for_the_settle_delay_after_the_registration(monkeypatch, data_channel):
    time = ManualTime()
    play, rtsp, _, _ = registered_play(monkeypatch, data_channel, time)
    await play()
    assert time.slept == [mr_register.DEFAULT_SETTLE_S] == [0.5]
    assert rtsp.sent_at[URL_SETUP] - rtsp.sent_at["updateMRPlaybackState"] == pytest.approx(0.5)


async def test_the_observer_gets_the_settle_and_the_times_to_the_url_setup_reply(monkeypatch, data_channel):
    time = ManualTime()
    play, _, observer, _ = registered_play(monkeypatch, data_channel, time, took=0.01)
    await play()
    [(_, settle_s, since_registration_s, since_now_playing_s)] = [e for e in observer.events if e[0] == "url_setup"]
    assert settle_s == 0.5
    assert since_registration_s == pytest.approx(0.51)  # the settle and the URL SETUP itself
    assert since_now_playing_s == pytest.approx(0.51 + 8 * 0.01)  # ... and the 8 requests after updateMRNowPlayingInfo


async def test_the_settle_delay_can_be_turned_off(monkeypatch, data_channel):
    time = ManualTime()
    play, rtsp, observer, _ = registered_play(monkeypatch, data_channel, time, settle="0")
    await play()
    assert time.slept == [] and URL_SETUP in rtsp.sent
    assert ("url_setup", 0.0, 0.0, 0.0) in observer.events


async def test_cancelling_during_the_settle_delay_sends_no_url_setup_and_tears_down(monkeypatch, data_channel):
    time = ManualTime(blocks=True)
    play, rtsp, _, protocol = registered_play(monkeypatch, data_channel, time)
    counter = CountingTeardown(protocol)
    task = play()
    await time.sleeping.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert URL_SETUP not in rtsp.sent and counter.count == 1


async def test_without_the_registration_there_is_no_settle_delay(monkeypatch, data_channel):
    time = ManualTime()
    play, rtsp, observer, _ = registered_play(monkeypatch, data_channel, time)
    monkeypatch.delenv("AIRPLAY_MR_REGISTER")
    await play()
    assert time.slept == [] and URL_SETUP in rtsp.sent
    assert [e for e in observer.events if e[0] == "url_setup"] == []


@pytest.mark.parametrize(("value", "seconds"), [(None, 0.5), ("", 0.5), ("0", 0.0), ("0.75", 0.75), ("10", 10.0)])
def test_settle_delay_override(value, seconds):
    environ = {} if value is None else {"AIRPLAY_MR_SETTLE_S": value}
    assert mr_register.settle_delay(environ) == seconds


@pytest.mark.parametrize("value", ["fast", "-1", "10.1", "nan", "inf"])
def test_a_settle_delay_that_makes_no_sense_is_refused(value):
    with pytest.raises(ValueError, match="AIRPLAY_MR_SETTLE_S"):
        mr_register.settle_delay({"AIRPLAY_MR_SETTLE_S": value})


# ---- configurable client name -------------------------------------------------------


def test_pairing_headers_carry_the_configured_client_name(monkeypatch):
    from pyatv.protocols.airplay.auth import hap

    monkeypatch.setenv("AIRPLAY_CLIENT_NAME", "Stage")
    assert hap._pairing_headers()["X-Apple-Client-Name"] == "Stage"
    monkeypatch.delenv("AIRPLAY_CLIENT_NAME")
    assert hap._pairing_headers()["X-Apple-Client-Name"] == "HomeStage"


def test_sender_name_follows_the_configured_client_name(monkeypatch):
    monkeypatch.setenv("AIRPLAY_CLIENT_NAME", "Stage")
    assert mr_register.sender_name() == "Stage"
    monkeypatch.delenv("AIRPLAY_CLIENT_NAME")
    assert mr_register.sender_name() == "HomeStage"


def test_pairing_headers_refuse_a_client_name_that_could_inject_headers(monkeypatch):
    from pyatv.protocols.airplay.auth import hap

    monkeypatch.setenv("AIRPLAY_CLIENT_NAME", "Stage\r\nX-Evil: 1")
    with pytest.raises(ValueError, match="AIRPLAY_CLIENT_NAME"):
        hap._pairing_headers()
