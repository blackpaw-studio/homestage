"""Live receiver swap: the slot, the sender that follows it, and the HLS endpoint."""

from __future__ import annotations

import pytest

from director.config import Credentials, DeviceConfig
from director.receiver_runtime import ReceiverNotReady, ReceiverRuntime, ReceiverSlot, SlotSender
from director.sender import Sender
from tests.fakes import FakeAtv, FakeStream

URL = "http://192.168.1.10:8765/index.m3u8"
OLD = ReceiverRuntime("Living Room", DeviceConfig(ip="192.168.1.50"), Credentials("OLD-CREDS"), "192.168.1.10")
NEW = ReceiverRuntime("Bedroom", DeviceConfig(ip="192.168.1.60"), Credentials("NEW-CREDS"), "192.168.1.11")


class RecordingConnect:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.streams: list[FakeStream] = []

    async def __call__(self, device, credentials):
        self.calls.append((device.ip, credentials.reveal()))
        stream = FakeStream()
        self.streams.append(stream)
        return FakeAtv(stream)


def factory(connect):
    def make(runtime: ReceiverRuntime) -> Sender:
        return Sender(runtime.device, runtime.credentials, connect=connect, environ={"AIRPLAY_MR_REGISTER": "1"},
                      busy_settle_s=0, source_grace_s=0)

    return make


def url_for(ip: str) -> str:
    return f"http://{ip}:8765"


async def test_a_play_after_apply_uses_the_new_device_and_credentials():
    connect = RecordingConnect()
    slot = ReceiverSlot(factory(connect), url_for)
    await slot.apply(OLD)
    sender = SlotSender(slot)
    first = await sender.play(URL)
    await first.stop()
    await slot.apply(NEW)
    second = await sender.play(URL)
    await second.stop()
    assert connect.calls == [("192.168.1.50", "OLD-CREDS"), ("192.168.1.60", "NEW-CREDS")]


async def test_a_session_already_open_keeps_its_connection_after_a_swap():
    connect = RecordingConnect()
    slot = ReceiverSlot(factory(connect), url_for)
    await slot.apply(OLD)
    session = await SlotSender(slot).play(URL)
    await slot.apply(NEW)
    assert not connect.streams[0].cancelled and not session.ended.done()
    await session.stop()
    assert connect.streams[0].cancelled


async def test_apply_old_restores_exactly():
    slot = ReceiverSlot(factory(RecordingConnect()), url_for)
    await slot.apply(OLD)
    before = (slot.current, slot.base_url())
    await slot.apply(NEW)
    assert slot.current is NEW and slot.base_url() == "http://192.168.1.11:8765"
    await slot.apply(OLD)
    assert (slot.current, slot.base_url()) == before


async def test_an_empty_slot_is_not_ready():
    slot = ReceiverSlot(factory(RecordingConnect()), url_for)
    assert slot.current is None
    with pytest.raises(ReceiverNotReady):
        await SlotSender(slot).play(URL)
    with pytest.raises(ReceiverNotReady):
        slot.base_url()
    await slot.apply(OLD)
    await slot.apply(None)
    assert slot.current is None
    with pytest.raises(ReceiverNotReady):
        await SlotSender(slot).play(URL)


# ---- the HLS endpoint follows the slot --------------------------------------------------

from director.hls_server import HlsEndpoint  # noqa: E402


class FakeSite:
    def __init__(self, log: list, host: str) -> None:
        self.log, self.host = log, host

    async def cleanup(self) -> None:
        self.log.append(("cleanup", self.host))


class FakeSiteFactory:
    def __init__(self, fail_on: set[str] = frozenset()) -> None:
        self.log: list = []
        self.fail_on = set(fail_on)

    async def __call__(self, app, host, port):
        if host in self.fail_on:
            raise OSError(f"cannot bind {host}")
        self.log.append(("start", host, port))
        return FakeSite(self.log, host)


async def test_rebind_starts_the_new_site_before_cleaning_up_the_old_one():
    sites = FakeSiteFactory()
    endpoint = HlsEndpoint(object(), 8765, sites)
    await endpoint.bind("192.168.1.10")
    await endpoint.bind("192.168.1.11")
    assert sites.log == [("start", "192.168.1.10", 8765), ("start", "192.168.1.11", 8765),
                         ("cleanup", "192.168.1.10")]
    assert endpoint.bound_ip == "192.168.1.11"


async def test_rebinding_the_same_ip_does_nothing():
    sites = FakeSiteFactory()
    endpoint = HlsEndpoint(object(), 8765, sites)
    await endpoint.bind("192.168.1.10")
    await endpoint.bind("192.168.1.10")
    assert sites.log == [("start", "192.168.1.10", 8765)]


async def test_a_failed_bind_keeps_the_old_site_serving():
    sites = FakeSiteFactory(fail_on={"192.168.1.99"})
    endpoint = HlsEndpoint(object(), 8765, sites)
    await endpoint.bind("192.168.1.10")
    with pytest.raises(OSError):
        await endpoint.bind("192.168.1.99")
    assert endpoint.bound_ip == "192.168.1.10"
    assert sites.log == [("start", "192.168.1.10", 8765)]


async def test_none_unbinds():
    sites = FakeSiteFactory()
    endpoint = HlsEndpoint(object(), 8765, sites)
    await endpoint.bind("192.168.1.10")
    await endpoint.bind(None)
    await endpoint.bind(None)
    assert endpoint.bound_ip is None
    assert sites.log == [("start", "192.168.1.10", 8765), ("cleanup", "192.168.1.10")]


async def test_slot_apply_with_a_failing_bind_keeps_the_old_runtime_and_site():
    sites = FakeSiteFactory(fail_on={NEW.bind_ip})
    endpoint = HlsEndpoint(object(), 8765, sites)
    slot = ReceiverSlot(factory(RecordingConnect()), url_for, endpoint)
    await slot.apply(OLD)
    with pytest.raises(OSError):
        await slot.apply(NEW)
    assert slot.current is OLD and endpoint.bound_ip == OLD.bind_ip
    assert slot.base_url() == "http://192.168.1.10:8765"
