"""The one-shot Home Assistant probe: version, every calendar, and a distinct failure for each cause."""

import aiohttp
import pytest
from aiohttp import web

from director.config import HaConfig
from director.setup_cli.ha_probe import Calendar, probe
from director.setup_cli.result import UnreachableError, UserError
from tests.fake_ha import TOKEN, FakeHa, state


@pytest.fixture
async def connect():
    async with aiohttp.ClientSession() as session:
        yield session.ws_connect


@pytest.fixture
def home(aiohttp_server):
    async def serve(fake: FakeHa) -> HaConfig:
        server = await aiohttp_server(fake.app())
        return HaConfig(url=str(server.make_url("/")))

    return serve


async def test_reports_the_version_and_every_calendar(home, connect):
    ids = [f"calendar.c{n:02}" for n in range(60)]  # more than the entity picker's 50
    fake = FakeHa([state(i, "off", f"Cal {i}") for i in reversed(ids)] + [state("light.kitchen", "on")])
    fake.ha_version = "2027.1.3"
    report = await probe(await home(fake), TOKEN, connect)
    assert report.version == "2027.1.3"
    assert [c.entity_id for c in report.calendars] == ids
    assert report.calendars[0] == Calendar("calendar.c00", "Cal calendar.c00")


@pytest.mark.parametrize("token", [None, ""])
async def test_missing_token_is_a_user_problem_naming_the_variable(token):
    async def never(_url):
        raise AssertionError("must not connect without a token")

    with pytest.raises(UserError) as caught:
        await probe(HaConfig(url="http://ha.invalid:8123"), token, never)
    assert caught.value.code == "ha_token_missing"
    assert "HOMEVIEW_HA_TOKEN" in caught.value.fix


async def test_rejected_token_is_a_user_problem_and_is_not_echoed(home, connect):
    with pytest.raises(UserError) as caught:
        await probe(await home(FakeHa()), "SENTINEL-WRONG-TOKEN", connect)
    assert caught.value.code == "ha_auth_invalid"
    assert "SENTINEL" not in caught.value.message + caught.value.fix


async def test_refused_connection_is_unreachable(connect):
    async def refused(_url):
        raise aiohttp.ClientConnectionError("refused")

    with pytest.raises(UnreachableError) as caught:
        await probe(HaConfig(url="http://ha.invalid:8123"), TOKEN, refused)
    assert caught.value.code == "ha_unreachable"
    assert "http://ha.invalid:8123" in caught.value.message


async def test_silence_after_auth_times_out_as_unreachable(home, connect):
    fake = FakeHa()
    fake.answer_get_states = False
    with pytest.raises(UnreachableError) as caught:
        await probe(await home(fake), TOKEN, connect, timeout_s=0.2)
    assert caught.value.code == "ha_unreachable"


@pytest.mark.parametrize("hello", ['{"type": "welcome"}', "not json", None])
async def test_a_server_that_is_not_home_assistant_is_unreachable(aiohttp_server, connect, hello):
    async def handler(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        if hello is not None:
            await ws.send_str(hello)
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/api/websocket", handler)
    server = await aiohttp_server(app)
    with pytest.raises(UnreachableError):
        await probe(HaConfig(url=str(server.make_url("/"))), TOKEN, connect)


async def test_refused_get_states_is_a_user_problem(home, connect):
    class Refuses(FakeHa):
        async def _command(self, ws, msg):
            await ws.send_json({"id": msg["id"], "type": "result", "success": False})

    with pytest.raises(UserError) as caught:
        await probe(await home(Refuses()), TOKEN, connect)
    assert caught.value.code == "ha_refused"
