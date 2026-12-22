"""`setup doctor`: every check runs, each failure says how to fix it, and only --play starts a show."""

import json
import socket
from datetime import datetime, timezone

import aiohttp
import pytest
from aiohttp import web

from director.api import origin_guard
from director.interfaces import Address
from tests.fake_ha import TOKEN, FakeHa, state
from tests.fakes import FakeClock


class SteppingClock(FakeClock):
    """Sleeping moves time on at once, so a poll loop runs to its deadline without waiting."""

    async def sleep(self, seconds: float) -> None:
        self._mono += seconds


class FakeDirector:
    """The routes doctor calls, with the state a test wants them to report."""

    def __init__(self) -> None:
        self.receiver = {"configured": True, "managed_by_config": False, "ip": "192.168.4.226"}
        self.states = ["idle"]  # successive /api/status states; the last one repeats
        self.found = True
        self.play_reply = (200, {"ok": True})
        self.posts: list[tuple[str, object]] = []

    def app(self) -> web.Application:
        app = web.Application(middlewares=[origin_guard(None)])
        app.router.add_get("/healthz", self._healthz)
        app.router.add_get("/api/receiver", self._receiver)
        app.router.add_get("/api/status", self._status)
        app.router.add_post("/api/receiver/scan", self._scan)
        app.router.add_post("/play-now", self._play_now)
        return app

    async def _healthz(self, _request):
        return web.json_response({"ok": True})

    async def _receiver(self, _request):
        return web.json_response(self.receiver)

    async def _status(self, _request):
        current = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return web.json_response({"state": current, "last_end_reason": None})

    async def _scan(self, request):
        self.posts.append(("/api/receiver/scan", await request.json()))
        if self.receiver["managed_by_config"]:
            return web.json_response({"error": "managed_by_config"}, status=409)
        if not self.found:
            return web.json_response({"error": "not_found"}, status=404)
        return web.json_response({"receiver": {"ip": self.receiver["ip"]}})

    async def _play_now(self, request):
        self.posts.append(("/play-now", await request.json()))
        status, body = self.play_reply
        return web.json_response(body, status=status)

    def played(self) -> list[object]:
        return [body for path, body in self.posts if path == "/play-now"]


@pytest.fixture
async def install(tmp_path, aiohttp_server, make_deps, setup_cli):
    """Write a config for a running (or dead) director and fake HA, then run doctor against them."""
    sessions = []

    async def run(*flags, director: FakeDirector | None, ha: FakeHa | None = None, ha_configured=True,
                  config_text: str | None = None):
        if director is None:
            with socket.socket() as closed:
                closed.bind(("127.0.0.1", 0))
                port = closed.getsockname()[1]
        else:
            port = (await aiohttp_server(director.app())).port
        home = await aiohttp_server((ha or FakeHa([state("calendar.home", "off")])).app())
        config = {"hls": {"out_dir": str(tmp_path / "hls")}, "api": {"bind_ip": "127.0.0.1", "port": port},
                  "location": {"lat": 41.0, "lon": -122.4, "tz": "UTC"},
                  "state_path": str(tmp_path / "data" / "state.json")}
        if ha_configured:
            config["ha"] = {"url": str(home.make_url("/"))}
        path = tmp_path / "director.yaml"
        path.write_text(config_text if config_text is not None else json.dumps(config))
        session = aiohttp.ClientSession()
        sessions.append(session)
        deps = make_deps(environ={"HOMEVIEW_HA_TOKEN": TOKEN}, http=session, ws_connect=session.ws_connect,
                         host_addresses=lambda: [Address("192.168.4.15", 24, "eth0")],
                         clock=SteppingClock(datetime(2026, 1, 1, tzinfo=timezone.utc)))
        return await setup_cli("doctor", *flags, "--json", "--config", str(path), deps=deps)

    yield run
    for session in sessions:
        await session.close()


def checks(result) -> dict[str, str]:
    return {check["id"]: check["status"] for check in result.json["data"]["checks"]}


def check(result, check_id: str) -> dict:
    return next(c for c in result.json["data"]["checks"] if c["id"] == check_id)


ALL_IDS = ["config", "runtime", "ha", "director", "receiver_paired", "receiver_reachable", "stream"]


async def test_a_playing_install_is_all_green(install):
    director = FakeDirector()
    director.states = ["playing"]
    result = await install(director=director)
    assert result.code == 0 and result.json["ok"]
    assert checks(result) == dict.fromkeys(ALL_IDS, "pass")
    assert director.posts == [("/api/receiver/scan", {"ip": "192.168.4.226"})]
    assert TOKEN not in result.out + result.err


async def test_nothing_is_played_without_play(install):
    director = FakeDirector()
    result = await install(director=director)
    assert result.code == 0
    assert checks(result)["stream"] == "skip"
    assert director.played() == []


async def test_play_starts_one_minute_and_waits_for_the_picture(install):
    director = FakeDirector()
    director.states = ["idle", "starting", "starting", "playing"]
    result = await install("--play", director=director)
    assert result.code == 0 and checks(result)["stream"] == "pass"
    assert director.played() == [{"source_id": None, "duration_min": 1}]


@pytest.mark.parametrize("final", ["starting", "halted"])
async def test_play_that_never_reaches_playing_fails(install, final):
    director = FakeDirector()
    director.states = ["idle", final]
    result = await install("--play", director=director)
    assert result.code == 3 and checks(result)["stream"] == "fail"
    assert final in check(result, "stream")["message"]


async def test_no_source_points_to_the_gallery(install):
    director = FakeDirector()
    director.play_reply = (409, {"error": "no_source"})
    result = await install("--play", director=director)
    assert result.code == 2 and checks(result)["stream"] == "fail"
    assert "Gallery" in check(result, "stream")["fix"]


async def test_director_down_still_reports_config_and_ha(install):
    result = await install("--play", director=None)
    assert result.code == 3
    assert checks(result) == {"config": "pass", "runtime": "pass", "ha": "pass", "director": "fail",
                              "receiver_paired": "skip", "receiver_reachable": "skip", "stream": "skip"}
    assert check(result, "director")["fix"].startswith("start the director first")
    assert "director" in result.json["error"]["message"]


async def test_a_user_problem_wins_over_an_unreachable_one(install):
    ha = FakeHa()
    ha.reject_auth = True
    result = await install(director=None, ha=ha)
    assert result.code == 2
    assert checks(result)["ha"] == "fail" and checks(result)["director"] == "fail"
    assert "access token" in result.json["error"]["fix"]


async def test_an_invalid_config_fails_and_skips_what_needs_it(install):
    result = await install(director=None, config_text="api: {}\n")
    assert result.code == 2
    assert checks(result) == {**dict.fromkeys(ALL_IDS, "skip"), "config": "fail"}


async def test_without_home_assistant_the_check_is_skipped(install):
    result = await install(director=FakeDirector(), ha_configured=False)
    assert result.code == 0 and checks(result)["ha"] == "skip"


async def test_an_unpaired_receiver_is_not_scanned_or_played(install):
    director = FakeDirector()
    director.receiver = {"configured": False, "managed_by_config": False, "ip": None}
    result = await install("--play", director=director)
    assert result.code == 2
    assert checks(result)["receiver_paired"] == "fail"
    assert checks(result)["receiver_reachable"] == checks(result)["stream"] == "skip"
    assert "pair start" in check(result, "receiver_paired")["fix"]
    assert director.posts == []


async def test_a_receiver_the_director_cannot_see_fails(install):
    director = FakeDirector()
    director.found = False
    result = await install(director=director)
    assert result.code == 3 and checks(result)["receiver_reachable"] == "fail"
    assert "Local Network" in check(result, "receiver_reachable")["fix"]


async def test_a_receiver_managed_by_config_is_not_scanned(install):
    director = FakeDirector()
    director.receiver = {"configured": True, "managed_by_config": True, "ip": "192.168.4.226"}
    result = await install(director=director)
    assert result.code == 0 and checks(result)["receiver_reachable"] == "skip"
    assert director.posts == []
