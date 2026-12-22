"""`setup calendars list|set` against a fake Home Assistant and the real settings API."""

import json
from typing import Any

import aiohttp
import pytest

from tests.fake_ha import FakeHa, state
from tests.setup_cli.ha_setup import ENVIRON, refused, write_config
from tests.test_api_v2 import Env, body, harbor, put

SECRET_URL = "rtsp://viewer:SENTINEL-CAM-PASS@192.168.1.9:554/live"
FAMILY, WORK = "calendar.family", "calendar.work"


class Home:
    """A director (real settings API) and a Home Assistant with two calendars, both on loopback."""

    def __init__(self, env: Env, client, deps) -> None:
        self.env, self.client, self.deps = env, client, deps

    def saved(self):
        return self.env.store.current()


@pytest.fixture
async def home(aiohttp_server, aiohttp_client, tmp_path, make_deps):
    env = Env(tmp_path)
    client = await aiohttp_client(env.app())
    response = await put(client, body(0, sources=[harbor(url=SECRET_URL, crop=None)]))
    assert response.status == 200, await response.text()
    ha = await aiohttp_server(FakeHa([state(WORK, "off", "Work"), state(FAMILY, "off", "Family")]).app())
    write_config(tmp_path, str(ha.make_url("/")), client.server.port)
    async with aiohttp.ClientSession() as session:
        yield Home(env, client, make_deps(environ=ENVIRON, http=session, ws_connect=session.ws_connect))


async def test_list_names_every_calendar(home, setup_cli):
    run = await setup_cli("calendars", "list", "--json", deps=home.deps)
    assert run.code == 0
    assert run.json["data"] == {"calendars": [{"entity_id": FAMILY, "name": "Family"},
                                              {"entity_id": WORK, "name": "Work"}]}


async def test_set_saves_the_calendars_and_keeps_everything_else(home, setup_cli):
    before = home.saved()
    run = await setup_cli("calendars", "set", WORK, FAMILY, "--json", deps=home.deps)
    assert run.code == 0, run.out
    assert run.json["data"] == {"calendars": [WORK, FAMILY], "changed": True}
    after = home.saved()
    assert after.calendars == (WORK, FAMILY)
    assert (after.sources, after.rules, after.enabled, after.retry) == (
        before.sources, before.rules, before.enabled, before.retry)
    assert after.sources[0].url == SECRET_URL
    assert "SENTINEL" not in run.out + run.err


async def test_setting_the_same_list_changes_nothing(home, setup_cli):
    await setup_cli("calendars", "set", FAMILY, "--json", deps=home.deps)
    version = home.env.store.version
    run = await setup_cli("calendars", "set", FAMILY, "--json", deps=home.deps)
    assert (run.code, run.json["data"]["changed"]) == (0, False)
    assert home.env.store.version == version


async def test_a_calendar_home_assistant_lacks_is_refused(home, setup_cli):
    version = home.env.store.version
    run = await setup_cli("calendars", "set", FAMILY, "calendar.nope", "--json", deps=home.deps)
    assert (run.code, run.json["error"]["code"]) == (2, "unknown_calendar")
    assert "calendar.nope" in run.json["error"]["message"]
    assert home.env.store.version == version


class Scripted:
    """The real session, with each PUT answered by `on_put` first (None lets it through)."""

    def __init__(self, session, on_put) -> None:
        self._session, self._on_put = session, on_put
        self.puts: list[dict[str, Any]] = []

    def request(self, method: str, url: str, **kwargs: Any):
        if method != "PUT":
            return self._session.request(method, url, **kwargs)
        self.puts.append(kwargs["json"])
        return _Put(self._session, self._on_put, len(self.puts), url, kwargs)


class _Put:
    def __init__(self, session, on_put, number, url, kwargs) -> None:
        self.args = (session, on_put, number, url, kwargs)

    async def __aenter__(self):
        session, on_put, number, url, kwargs = self.args
        reply = await on_put(number)
        if reply is not None:
            return _Reply(*reply)
        self.inner = session.put(url, **kwargs)
        return await self.inner.__aenter__()

    async def __aexit__(self, *exc):
        if hasattr(self, "inner"):
            await self.inner.__aexit__(*exc)


class _Reply:
    def __init__(self, status: int, payload: Any) -> None:
        self.status, self._payload = status, payload

    async def json(self, **_kwargs):
        return json.loads(json.dumps(self._payload))


def scripted(home, on_put):
    from dataclasses import replace

    http = Scripted(home.deps.http, on_put)
    return replace(home.deps, http=http), http


async def test_a_stale_version_is_retried_once_with_the_newer_settings(home, setup_cli):
    async def web_ui_saves_first(number):
        if number == 1:
            version = home.env.store.version
            assert (await put(home.client, body(version, retry_count=7,
                                                sources=[harbor(url=SECRET_URL, crop=None)]))).status == 200

    deps, http = scripted(home, web_ui_saves_first)
    run = await setup_cli("calendars", "set", FAMILY, "--json", deps=deps)
    assert run.code == 0, run.out
    assert len(http.puts) == 2
    assert (home.saved().calendars, home.saved().retry.count) == ((FAMILY,), 7)


async def test_settings_that_keep_changing_give_up_after_one_retry(home, setup_cli):
    async def always_stale(_number):
        return 409, {"error": "stale"}

    deps, http = scripted(home, always_stale)
    run = await setup_cli("calendars", "set", FAMILY, "--json", deps=deps)
    assert (run.code, run.json["error"]["code"]) == (2, "settings_changed")
    assert len(http.puts) == 2


async def test_only_the_required_fields_and_calendars_are_sent(home, setup_cli):
    async def passthrough(_number):
        return None

    deps, http = scripted(home, passthrough)
    await setup_cli("calendars", "set", FAMILY, "--json", deps=deps)
    assert set(http.puts[0]["settings"]) == {"enabled", "retry_count", "sources", "rules", "calendars"}


async def test_refused_fields_are_named(home, setup_cli):
    async def invalid(_number):
        return 422, {"error": "invalid", "fields": {"calendars": "at most 10 calendars"}}

    deps, _ = scripted(home, invalid)
    run = await setup_cli("calendars", "set", FAMILY, "--json", deps=deps)
    assert (run.code, run.json["error"]["code"]) == (2, "settings_rejected")
    assert "calendars: at most 10 calendars" in run.json["error"]["message"]


@pytest.mark.parametrize("status, error, code", [
    (423, "settings_unreadable", "settings_unreadable"),
    (500, "save_failed", "save_failed"),
])
async def test_a_director_that_cannot_save_is_a_user_problem(home, setup_cli, status, error, code):
    async def cannot(_number):
        return status, {"error": error}

    deps, _ = scripted(home, cannot)
    run = await setup_cli("calendars", "set", FAMILY, "--json", deps=deps)
    assert (run.code, run.json["error"]["code"]) == (2, code)


async def test_director_down_exits_3(aiohttp_server, tmp_path, make_deps, setup_cli):
    ha = await aiohttp_server(FakeHa([state(FAMILY, "off")]).app())
    write_config(tmp_path, str(ha.make_url("/")), api_port=1)
    async with aiohttp.ClientSession() as session:
        deps = make_deps(environ=ENVIRON, http=session, ws_connect=session.ws_connect)
        run = await setup_cli("calendars", "set", FAMILY, "--json", deps=deps)
    assert (run.code, run.json["error"]["code"]) == (3, "director_unreachable")


async def test_list_without_home_assistant_exits_3(tmp_path, make_deps, setup_cli):
    write_config(tmp_path, "http://ha.invalid:8123")
    run = await setup_cli("calendars", "list", "--json", deps=make_deps(environ=ENVIRON, ws_connect=refused))
    assert run.code == 3
