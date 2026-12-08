"""HaClient.history: HA's recorded history over the websocket, parsed and bounded."""

import asyncio
from datetime import datetime, timedelta, timezone

import aiohttp
import pytest

from director.ha import HaClient, HaUnavailable, HistoryRecord, NullHa, parse_history
from tests.fake_ha import TOKEN, FakeHa, state, until
from tests.fakes import FakeClock

T0 = datetime(2026, 12, 5, 20, 0, tzinfo=timezone.utc)
COURIER = "device_tracker.courier"
STATUS = "sensor.delivery_status"


def epoch(dt: datetime) -> float:
    return dt.timestamp()


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def test_parse_history_reads_compressed_rows_with_utc_instants():
    raw = {STATUS: [{"s": "placed", "a": {"eta": 5}, "lu": epoch(at(0))},
                    {"s": "en_route", "lc": epoch(at(10)), "lu": epoch(at(11))}]}
    parsed = parse_history(raw)
    assert parsed[STATUS] == (HistoryRecord(at(0), "placed", {"eta": 5}),
                              HistoryRecord(at(11), "en_route", {"eta": 5}))
    assert parsed[STATUS][0].at.tzinfo is not None and parsed[STATUS][0].at.utcoffset() == timedelta(0)


def test_parse_history_falls_back_to_last_changed_and_carries_attributes_forward():
    raw = {COURIER: [{"s": "not_home", "a": {"latitude": 1.0}, "lc": epoch(at(0))},
                     {"s": "not_home", "lu": epoch(at(1))},
                     {"s": "home", "a": {"latitude": 2.0}, "lu": epoch(at(2))}]}
    records = parse_history(raw)[COURIER]
    assert [dict(r.attributes) for r in records] == [{"latitude": 1.0}, {"latitude": 1.0}, {"latitude": 2.0}]


def test_parse_history_drops_malformed_rows_and_entities():
    raw = {STATUS: [{"s": "ok", "lu": epoch(at(0))}, "junk", {"lu": epoch(at(1))}, {"s": 5, "lu": 1.0},
                    {"s": "x", "lu": "soon"}, {"s": "y", "lu": float("nan")}, {"s": "z"}],
           "bad": "nope", 7: []}
    assert parse_history(raw) == {STATUS: (HistoryRecord(at(0), "ok", {}),)}
    assert parse_history("nope") == {}


def test_parse_history_orders_records_by_time():
    raw = {STATUS: [{"s": "b", "lu": epoch(at(5))}, {"s": "a", "lu": epoch(at(1))}]}
    assert [r.state for r in parse_history(raw)[STATUS]] == ["a", "b"]


class Env:
    def __init__(self, fake, server, session, clock) -> None:
        self.fake, self.clock = fake, clock
        url = str(server.make_url("/api/websocket"))

        async def connect(u):
            return await session.ws_connect(u)

        self.client = HaClient(url, TOKEN, connect, clock, lambda: None)
        self.task = None

    async def start(self):
        self.client.set_entities([STATUS])
        self.task = asyncio.create_task(self.client.run())
        await until(lambda: self.client.connected)


@pytest.fixture
async def env(aiohttp_server):
    fake = FakeHa([state(STATUS, "placed")])
    fake.history = {STATUS: [{"s": "placed", "a": {"eta": 5}, "lu": epoch(at(0))},
                             {"s": "en_route", "lu": epoch(at(10))}]}
    server = await aiohttp_server(fake.app())
    session = aiohttp.ClientSession()
    e = Env(fake, server, session, FakeClock(T0))
    yield e
    if e.task is not None:
        e.task.cancel()
        await asyncio.gather(e.task, return_exceptions=True)
    await session.close()


async def test_history_returns_parsed_records(env):
    await env.start()
    got = await env.client.history([STATUS], at(-5), at(30), attributes=True)
    assert got == {STATUS: (HistoryRecord(at(0), "placed", {"eta": 5}),
                            HistoryRecord(at(10), "en_route", {"eta": 5}))}


async def test_history_asks_for_every_change_and_the_start_state(env):
    await env.start()
    await env.client.history([STATUS], at(-5), at(30), attributes=True)
    sent = env.fake.sent("history/history_during_period")[0]
    assert sent["entity_ids"] == [STATUS]
    assert sent["significant_changes_only"] is False
    assert sent["include_start_time_state"] is True
    assert sent["start_time"] == at(-5).isoformat() and sent["end_time"] == at(30).isoformat()
    assert not sent["no_attributes"] and not sent["minimal_response"]


async def test_history_without_attributes_asks_for_minimal_rows(env):
    await env.start()
    await env.client.history([STATUS], at(-5), at(30), attributes=False)
    sent = env.fake.sent("history/history_during_period")[0]
    assert sent["no_attributes"] is True and sent["minimal_response"] is True


async def test_history_times_out_on_the_injected_clock(env):
    env.fake.answer_history = False
    await env.start()
    task = asyncio.create_task(env.client.history([STATUS], at(-5), at(30), attributes=False))
    await until(lambda: env.fake.sent("history/history_during_period"))
    await env.clock.advance(16)
    with pytest.raises(HaUnavailable, match="too long"):
        await task


async def test_history_waits_as_long_as_the_caller_allows(env):
    env.fake.answer_history = False
    await env.start()
    task = asyncio.create_task(env.client.history([STATUS], at(-5), at(30), attributes=False, timeout=45))
    await until(lambda: env.fake.sent("history/history_during_period"))
    await env.clock.advance(16)
    assert not task.done()
    await env.clock.advance(30)
    with pytest.raises(HaUnavailable, match="too long"):
        await task


async def test_history_raises_when_home_assistant_refuses(env):
    env.fake.refuse_history = True
    await env.start()
    with pytest.raises(HaUnavailable, match="refused"):
        await env.client.history([STATUS], at(-5), at(30), attributes=False)


async def test_history_raises_when_disconnected(env):
    with pytest.raises(HaUnavailable):
        await env.client.history([STATUS], at(-5), at(30), attributes=False)


async def test_history_raises_when_the_connection_drops_mid_call(env):
    env.fake.answer_history = False
    await env.start()
    task = asyncio.create_task(env.client.history([STATUS], at(-5), at(30), attributes=False))
    await until(lambda: env.fake.sent("history/history_during_period"))
    await env.fake.drop()
    with pytest.raises(HaUnavailable):
        await task


async def test_null_ha_has_no_history():
    with pytest.raises(HaUnavailable):
        await NullHa().history([STATUS], at(0), at(1), attributes=False)
