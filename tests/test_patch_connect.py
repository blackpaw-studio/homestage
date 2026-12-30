"""The local pyatv patch: a connect that fails, or is cancelled, leaves nothing open.

Real `pyatv.connect`, facade, AirPlay session, MRP tunnel and Companion protocol. Only the
sockets (`loop.create_connection`) and the handshakes that need a device are faked.
"""

from __future__ import annotations

import asyncio
from ipaddress import IPv4Address

import pyatv
import pytest
from pyatv import conf, exceptions
from pyatv.const import OperatingSystem, Protocol
from pyatv.interface import DeviceInfo
from pyatv.protocols.airplay import ap2_session
from pyatv.protocols.companion import protocol as companion_protocol
from pyatv.protocols.mrp import protocol as mrp_protocol
from pyatv.support import http
from pyatv.support.rtsp import RtspSession

HAP = ":".join(["aa" * 32, "bb" * 32, "cc" * 36, "dd" * 36])
CONTROL, EVENT, DATA, COMPANION = 7000, 7001, 7002, 49153


class FakeSocket:
    @staticmethod
    def getpeername():
        return ("192.0.2.40", CONTROL)

    getsockname = getpeername


class FakeTransport(asyncio.Transport):
    def __init__(self, port: int, protocol: asyncio.Protocol, broken: bool) -> None:
        super().__init__()
        self.port, self.broken, self.closed = port, broken, False
        self.protocol = protocol
        protocol.connection_made(self)

    def get_extra_info(self, name, default=None):
        return FakeSocket if name == "socket" else default

    def write(self, data) -> None:
        if self.broken:
            raise BrokenPipeError("peer is gone")

    def is_closing(self) -> bool:
        return self.closed

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            asyncio.get_running_loop().call_soon(self.protocol.connection_lost, None)


class Network:
    """The Apple TV's ports. `refuse` and `hang` name ports that don't accept; `broken` ones accept
    and then fail on the first write."""

    def __init__(self) -> None:
        self.refuse: set[int] = set()
        self.hang: set[int] = set()
        self.broken: set[int] = set()
        self.transports: list[FakeTransport] = []
        self.sessions: list = []
        self.reached = asyncio.Event()  # a connect is hanging

    async def create_connection(self, factory, host, port, **_kwargs):
        if port in self.refuse:
            raise ConnectionRefusedError("refused")
        if port in self.hang:
            self.reached.set()
            await asyncio.get_running_loop().create_future()
        protocol = factory()
        transport = FakeTransport(port, protocol, port in self.broken)
        self.transports.append(transport)
        return transport, protocol

    @property
    def open_ports(self) -> list[int]:
        return [t.port for t in self.transports if not t.closed]


class Verifier:
    def encryption_keys(self, *_args):
        return b"k" * 32, b"k" * 32


@pytest.fixture
async def network(monkeypatch):
    net = Network()
    monkeypatch.setattr(asyncio.get_running_loop(), "create_connection", net.create_connection)

    async def verify(_credentials, _connection):
        return Verifier()

    async def setup(_self, body):
        return {"eventPort": EVENT} if "streams" not in body else {"streams": [{"dataPort": DATA}]}

    async def record(_self):
        return None

    async def start_mrp(self, skip_initial_messages=False):  # the device information exchange
        await self.connection.connect()

    real_session = http.create_session

    async def create_session(session=None):
        manager = await real_session(session)
        net.sessions.append(manager.session)
        return manager

    monkeypatch.setattr(ap2_session, "verify_connection", verify)
    monkeypatch.setattr(ap2_session.AP2Session, "_setup", setup)
    monkeypatch.setattr(RtspSession, "record", record)
    monkeypatch.setattr(mrp_protocol.MrpProtocol, "start", start_mrp)
    monkeypatch.setattr(http, "create_session", create_session)
    yield net
    for session in net.sessions:
        await session.close()


def apple_tv() -> conf.AppleTV:
    tvos = DeviceInfo({DeviceInfo.OPERATING_SYSTEM: OperatingSystem.TvOS})
    config = conf.AppleTV(IPv4Address("192.0.2.40"), "Living Room", device_info=tvos)
    airplay = {"features": "0x4A7FDFD5,0xBC157FDE", "model": "AppleTV14,1", "osvers": "18.0", "flags": "0x244"}
    config.add_service(conf.ManualService("ATV-LIVING", Protocol.AirPlay, CONTROL, airplay, credentials=HAP))
    config.add_service(conf.ManualService("ATV-LIVING", Protocol.Companion, COMPANION, {}, credentials=HAP))
    return config


def assert_nothing_left(network: Network) -> None:
    assert network.open_ports == []
    assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()] == []
    assert all(session.closed for session in network.sessions)


async def connect():
    return await pyatv.connect(apple_tv(), asyncio.get_running_loop())


async def test_companion_refusing_after_the_tunnel_is_up_leaves_nothing_open(network):
    network.refuse = {COMPANION}
    with pytest.raises(ConnectionRefusedError):
        await connect()
    assert [t.port for t in network.transports] == [CONTROL, EVENT, DATA]  # the tunnel was up
    assert_nothing_left(network)


async def test_companion_failing_its_handshake_closes_its_own_socket_too(network, monkeypatch):
    async def fail(_self):
        raise exceptions.ProtocolError("handshake")

    monkeypatch.setattr(companion_protocol.CompanionProtocol, "_setup_encryption", fail)
    network.broken = {COMPANION}  # so that saying goodbye fails at once instead of timing out
    with pytest.raises(exceptions.AuthenticationError, match="handshake"):
        await connect()
    assert [t.port for t in network.transports] == [CONTROL, EVENT, DATA, COMPANION]
    assert_nothing_left(network)


@pytest.mark.parametrize("port", [EVENT, DATA])
async def test_a_tunnel_failing_halfway_leaves_nothing_open(network, port):
    network.refuse = {port}
    with pytest.raises(exceptions.ProtocolError, match="remote control channel"):
        await connect()
    assert network.transports and network.transports[0].port == CONTROL
    assert_nothing_left(network)


@pytest.mark.parametrize("port", [DATA, COMPANION])
async def test_cancelling_a_connect_leaves_nothing_open(network, port):
    network.hang = {port}
    attempt = asyncio.create_task(connect())
    await network.reached.wait()
    attempt.cancel()
    with pytest.raises(asyncio.CancelledError):
        await attempt
    assert_nothing_left(network)


async def test_an_error_while_cleaning_up_does_not_replace_the_failure(network, monkeypatch):
    def broken_stop(_self):
        raise RuntimeError("cleanup")

    monkeypatch.setattr(ap2_session.AP2Session, "stop", broken_stop)
    network.refuse = {COMPANION}
    with pytest.raises(ConnectionRefusedError):
        await connect()
    assert all(session.closed for session in network.sessions)


async def test_a_successful_connect_keeps_the_tunnel_open(network, monkeypatch):
    async def start(_self):
        return None

    monkeypatch.setattr("pyatv.protocols.companion.api.CompanionAPI.connect", start)
    monkeypatch.setattr("pyatv.protocols.companion.CompanionPower.initialize", start)
    atv = await connect()
    assert network.open_ports == [CONTROL, EVENT, DATA]
    await asyncio.gather(*atv.close(), return_exceptions=True)
    assert network.open_ports == []
