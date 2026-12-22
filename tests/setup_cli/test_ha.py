"""`setup ha check`: one report of the version, the token and the calendar count, or why not."""

import aiohttp
import pytest

from tests.fake_ha import TOKEN, FakeHa, state
from tests.setup_cli.ha_setup import ENVIRON, refused, write_config


@pytest.fixture
async def session():
    async with aiohttp.ClientSession() as s:
        yield s


async def test_reports_version_auth_and_calendar_count(aiohttp_server, session, tmp_path, make_deps, setup_cli):
    fake = FakeHa([state("calendar.family", "off"), state("calendar.work", "on"), state("light.a", "on")])
    server = await aiohttp_server(fake.app())
    write_config(tmp_path, str(server.make_url("/")))
    run = await setup_cli("ha", "check", "--json",
                          deps=make_deps(environ=ENVIRON, ws_connect=session.ws_connect))
    assert run.code == 0
    assert run.json["step"] == "ha.check"
    assert run.json["data"] == {"version": "2026.12.0", "auth": "ok", "calendar_count": 2}
    assert TOKEN not in run.out + run.err


async def test_home_assistant_not_configured_is_a_user_problem(tmp_path, setup_cli):
    write_config(tmp_path, None)
    run = await setup_cli("ha", "check", "--json")
    assert run.code == 2
    assert run.json["error"]["code"] == "ha_not_configured"
    assert "--ha-url" in run.json["error"]["fix"]


async def test_missing_token_is_a_user_problem(tmp_path, setup_cli):
    write_config(tmp_path, "http://ha.invalid:8123")
    run = await setup_cli("ha", "check", "--json")
    assert (run.code, run.json["error"]["code"]) == (2, "ha_token_missing")


async def test_unreachable_home_assistant_exits_3(tmp_path, make_deps, setup_cli):
    write_config(tmp_path, "http://ha.invalid:8123")
    run = await setup_cli("ha", "check", "--json", deps=make_deps(environ=ENVIRON, ws_connect=refused))
    assert (run.code, run.json["error"]["code"]) == (3, "ha_unreachable")
