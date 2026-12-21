"""HaClient.call_service: the one read-only service call (calendar.get_events), allowlisted and bounded."""

import asyncio
from datetime import datetime, timezone

import aiohttp
import pytest

from director.ha import HaClient, HaUnavailable, NullHa
from tests.fake_ha import TOKEN, FakeHa, state, until
from tests.fakes import FakeClock

T0 = datetime(2026, 12, 5, 20, 0, tzinfo=timezone.utc)
CAL = "calendar.family"
GET_EVENTS = ("calendar", "get_events")
RESPONSE = {CAL: {"events": [{"summary": "Dentist", "start": "2026-12-05T15:00:00-05:00",
                              "end": "2026-12-05T16:00:00-05:00"}]}}
WINDOW = {"start_date_time": "2026-12-05T00:00:00-05:00", "end_date_time": "2026-12-06T00:00:00-05:00"}


class Env:
    def __init__(self, fake, server, session, clock) -> None:
        self.fake, self.clock = fake, clock
        url = str(server.make_url("/api/websocket"))

        async def connect(u):
            return await session.ws_connect(u)

        self.client = HaClient(url, TOKEN, connect, clock, lambda: None)
        self.task = None

    async def start(self):
        self.client.set_entities([CAL])
        self.task = asyncio.create_task(self.client.run())
        await until(lambda: self.client.connected)


@pytest.fixture
async def env(aiohttp_server):
    fake = FakeHa([state(CAL, "off", "Family")])
    fake.service_responses = {GET_EVENTS: RESPONSE}
    server = await aiohttp_server(fake.app())
    session = aiohttp.ClientSession()
    e = Env(fake, server, session, FakeClock(T0))
    yield e
    if e.task is not None:
        e.task.cancel()
        await asyncio.gather(e.task, return_exceptions=True)
    await session.close()


async def test_get_events_returns_the_response_payload(env):
    await env.start()
    got = await env.client.call_service("calendar", "get_events", WINDOW, {"entity_id": [CAL]})
    assert got == RESPONSE


async def test_the_call_asks_for_a_response_with_the_data_and_target(env):
    await env.start()
    await env.client.call_service("calendar", "get_events", WINDOW, {"entity_id": [CAL]})
    sent = env.fake.sent("call_service")[0]
    assert (sent["domain"], sent["service"]) == GET_EVENTS
    assert sent["return_response"] is True
    assert sent["service_data"] == WINDOW and sent["target"] == {"entity_id": [CAL]}


async def test_a_service_outside_the_read_only_allowlist_is_refused_and_nothing_is_sent(env):
    await env.start()
    with pytest.raises(HaUnavailable, match="not allowed"):
        await env.client.call_service("light", "turn_on", None, {"entity_id": ["light.kitchen"]})
    assert env.fake.sent("call_service") == []


async def test_call_service_times_out_on_the_injected_clock(env):
    env.fake.answer_services = False
    await env.start()
    task = asyncio.create_task(env.client.call_service("calendar", "get_events", WINDOW, {"entity_id": [CAL]}))
    await until(lambda: env.fake.sent("call_service"))
    await env.clock.advance(16)
    with pytest.raises(HaUnavailable, match="too long"):
        await task


async def test_call_service_raises_when_home_assistant_refuses(env):
    env.fake.refuse_services = True
    await env.start()
    with pytest.raises(HaUnavailable, match="refused"):
        await env.client.call_service("calendar", "get_events", WINDOW, {"entity_id": [CAL]})


async def test_call_service_raises_when_disconnected(env):
    with pytest.raises(HaUnavailable):
        await env.client.call_service("calendar", "get_events", WINDOW, {"entity_id": [CAL]})


async def test_call_service_raises_when_the_connection_drops_mid_call(env):
    env.fake.answer_services = False
    await env.start()
    task = asyncio.create_task(env.client.call_service("calendar", "get_events", WINDOW, {"entity_id": [CAL]}))
    await until(lambda: env.fake.sent("call_service"))
    await env.fake.drop()
    with pytest.raises(HaUnavailable):
        await task


async def test_null_ha_has_no_services():
    with pytest.raises(HaUnavailable):
        await NullHa().call_service("calendar", "get_events", WINDOW, {"entity_id": [CAL]})
