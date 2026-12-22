"""The CalDAV account check, and the native calendars as the director wires them."""

import asyncio
import base64
import json
import logging
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from aiohttp import ClientSession, web

from director.activities.model import AGENDA_TODAY
from director.agenda.build import build_agenda, native_calendars
from director.agenda.config import CalDavAccount, IcsLink
from director.agenda.source import CalendarFailed
from director.agenda.view import WithVirtualStates
from director.api_calendars import CHECK_PATH, install_calendar_check
from director.ha import NullHa
from director.user_http import UserHttp, UserReply
from tests.fake_caldav import (PASSWORD, USERNAME, FakeCalDav, collection, home_set, ics, multistatus, principal,
                               resource)
from tests.fakes import FakeClock, settle
from tests.test_main import AGENDA_RULE, OWN_HOST, _boot, _cfg
from tests.test_runner import Harness, at, settings

DAV = "https://dav.example.com"
CALENDAR = f"{DAV}/cal/home/"
OTHER = "https://other.example.net"
LINK = "https://cal.example/SENTINEL-link/basic.ics"

SAVED = CalDavAccount(id="dav", name="Dav", server=DAV, username=USERNAME, password=PASSWORD)

ROUTES = {
    ("PROPFIND", f"{DAV}/.well-known/caldav"): (207, principal("/p/")),
    ("PROPFIND", f"{DAV}/p/"): (207, home_set("/cal/")),
    ("PROPFIND", f"{DAV}/cal/"): (207, multistatus(collection("/cal/home/", "Home", color="#FF2968FF"))),
}
FOUND = {"calendars": [{"url": CALENDAR, "name": "Home", "color": "#ff2968"}]}


# ---- the check API ----------------------------------------------------------------------------


@pytest.fixture
def serve(aiohttp_client):
    """A client for the check alone, with `SAVED` as the saved account."""

    async def make(transport, **kwargs):
        app = web.Application()
        install_calendar_check(app, UserHttp(transport=transport), lambda: (SAVED,), **kwargs)
        return await aiohttp_client(app)

    return make


def login(**changes) -> dict:
    return {"server": DAV, "username": USERNAME, "source_id": "dav", **changes}


async def checked(client, payload) -> tuple[int, dict]:
    response = await client.post(CHECK_PATH, json=payload)
    return response.status, await response.json()


@pytest.mark.parametrize("changes", [
    {"server": OTHER},
    {"server": f"{DAV}/elsewhere/"},
    {"username": "someone@example.com"},
    {"source_id": "another-account"},
    {"source_id": None},
])
async def test_the_check_never_sends_a_stored_password_to_another_server(serve, changes):
    transport = FakeCalDav(ROUTES)
    status, body = await checked(await serve(transport), login(**changes))
    assert status == 422 and list(body["fields"]) == ["password"]
    assert transport.sent == []


async def test_the_saved_account_is_checked_with_its_stored_password(serve):
    assert await checked(await serve(FakeCalDav(ROUTES)), login()) == (200, FOUND)


async def test_a_new_account_is_checked_with_the_typed_password(serve):
    payload = {"server": f" {DAV} ", "username": USERNAME, "password": PASSWORD}
    assert await checked(await serve(FakeCalDav(ROUTES)), payload) == (200, FOUND)


async def test_a_refused_login_is_a_fixed_reason(serve, caplog):
    caplog.set_level(logging.DEBUG)
    status, body = await checked(await serve(FakeCalDav(ROUTES)), login(password="SENTINEL-wrong"))
    assert (status, body) == (502, {"error": "auth failed"})
    assert "SENTINEL" not in caplog.text


@pytest.mark.parametrize("payload, field", [
    (login(server="http://dav.example.com"), "server"),
    (login(server=f"https://{USERNAME}:SENTINEL-pw@dav.example.com", password="SENTINEL-typed"), "server"),
    ({"username": USERNAME, "password": "SENTINEL-typed"}, "server"),
    (login(username="a:b", password="SENTINEL-typed"), "username"),
    (login(password=["SENTINEL-list"]), "password"),
    (login(password=""), "password"),
    (login(source_id="Not A Slug"), "source_id"),
])
async def test_a_bad_field_is_named_and_nothing_is_sent_or_echoed(serve, payload, field):
    transport = FakeCalDav(ROUTES)
    status, body = await checked(await serve(transport), payload)
    assert status == 422 and field in body["fields"]
    assert "SENTINEL" not in json.dumps(body) and transport.sent == []


@pytest.mark.parametrize("data, content_type, status", [
    ("{}", "text/plain", 415),
    ("{", "application/json", 400),
    ("[]", "application/json", 400),
    (json.dumps(login(extra=1)), "application/json", 400),
])
async def test_a_request_of_the_wrong_shape_is_refused(serve, data, content_type, status):
    client = await serve(FakeCalDav(ROUTES))
    response = await client.post(CHECK_PATH, data=data, headers={"Content-Type": content_type})
    assert response.status == status


class Hung(FakeCalDav):
    """Answers nothing until released."""

    def __init__(self):
        super().__init__(ROUTES)
        self.asked, self.release, self.abandoned = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self.events: list[str] = []

    async def __call__(self, *args):
        self.asked.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.abandoned.set()
            self.events.append("abandoned")
            raise
        return await super().__call__(*args)

    async def close(self) -> None:
        self.events.append("closed")


async def test_only_one_check_runs_at_a_time(serve):
    transport = Hung()
    client = await serve(transport)
    first = asyncio.create_task(checked(client, login()))
    async with asyncio.timeout(5):
        await transport.asked.wait()
        assert await checked(client, login()) == (429, {"error": "busy"})
    transport.release.set()
    assert await first == (200, FOUND)
    assert await checked(client, login()) == (200, FOUND)


async def test_a_client_that_leaves_frees_the_check():
    """Served as the director serves it: aiohttp's test server cancels handlers on disconnect, the director's not."""
    from director.__main__ import _start_site

    transport = Hung()
    app = web.Application()
    install_calendar_check(app, UserHttp(transport=transport), lambda: (SAVED,))
    runner = await _start_site(app, "127.0.0.1", 0)
    url = f"http://127.0.0.1:{runner.addresses[0][1]}{CHECK_PATH}"
    try:
        async with ClientSession() as session, asyncio.timeout(5):
            first = asyncio.create_task(session.post(url, json=login()))
            await transport.asked.wait()
            first.cancel()  # the client hangs up
            await transport.abandoned.wait()
            transport.release.set()
            async with session.post(url, json=login()) as again:
                assert (again.status, await again.json()) == (200, FOUND)
    finally:
        transport.release.set()
        await runner.cleanup()


async def test_services_cancel_a_check_in_flight_before_closing_its_client(aiohttp_client, tmp_path, monkeypatch):
    transport = Hung()
    services = services_with(tmp_path, monkeypatch, transport)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    new = {"server": DAV, "username": USERNAME, "password": PASSWORD}
    first = asyncio.create_task(checked(client, new))
    async with asyncio.timeout(5):
        await transport.asked.wait()
        await services.close()
        assert await first == (503, {"error": "shutting_down"})
    assert transport.events == ["abandoned", "closed"]
    assert await checked(client, new) == (503, {"error": "shutting_down"})
    assert transport.sent == []


async def test_a_server_that_never_finishes_gives_up_and_frees_the_check(serve):
    client = await serve(Hung(), timeout_s=0)
    assert await checked(client, login()) == (502, {"error": "timed out"})
    assert await checked(client, login()) == (502, {"error": "timed out"})


async def test_an_unexpected_failure_logs_only_its_type(serve, caplog):
    async def broken(*_args):
        raise RuntimeError(f"{DAV} {PASSWORD}")

    broken.close = None
    assert await checked(await serve(broken), login()) == (502, {"error": "unreachable"})
    assert "RuntimeError" in caplog.text and "SENTINEL" not in caplog.text


# ---- wiring -----------------------------------------------------------------------------------


def timed(start: str, end: str) -> str:
    return ics("UID:dentist", "SUMMARY:Dentist", f"DTSTART;TZID=America/New_York:20261221T{start}",
               f"DTEND;TZID=America/New_York:20261221T{end}")


def around_today(summary: str) -> str:
    """An all-day event from yesterday to the day after tomorrow, so it covers today in any zone."""
    first, after = date.today() - timedelta(days=1), date.today() + timedelta(days=2)
    return ics(f"UID:{summary}", f"SUMMARY:{summary}", f"DTSTART;VALUE=DATE:{first:%Y%m%d}",
               f"DTEND;VALUE=DATE:{after:%Y%m%d}")


class Feeds:
    """The link's feed and the CalDAV calendar's report."""

    def __init__(self, feed: str, report: bytes = b"") -> None:
        self.feed, self.report = feed.encode(), report

    async def __call__(self, method, url, headers, body, max_body):
        if (method, str(url)) == ("GET", LINK):
            return UserReply(200, LINK, {}, self.feed)
        if (method, str(url)) == ("REPORT", CALENDAR):
            return UserReply(207, CALENDAR, {}, self.report)
        return UserReply(404, str(url), {}, b"")

    async def close(self):
        pass


async def until(poller, ready) -> None:
    """Wait for the poller to announce something that satisfies `ready` (expansion runs in another process)."""
    changed = asyncio.Event()
    remove = poller.add_listener(changed.set)
    async with asyncio.timeout(60):
        while not ready():
            await changed.wait()
            changed.clear()
    remove()


async def test_an_agenda_rule_plays_from_a_link_with_no_home_assistant(tmp_path):
    link = IcsLink(id="family", name="Family", url=LINK)
    value = replace(settings(agenda_rule()), calendar_sources=(link,))
    ha, agenda = NullHa(), Later()
    harness = Harness(tmp_path, start=at(date(2026, 12, 21), 8), value=value,
                      ha_view=lambda _fake: WithVirtualStates(ha, {AGENDA_TODAY: agenda}))
    native = native_calendars(harness.clock, UserHttp(transport=Feeds(timed("083000", "090000"))))
    poller = agenda.poller = build_agenda(harness.settings, _no_ha_fetch, ha.entity, harness.clock,
                                          lambda: harness.zone, native.factories())
    poller.add_listener(harness.runner.agenda_changed)
    async with harness as h:
        task = asyncio.create_task(poller.run())
        try:
            await until(poller, lambda: poller.entity(AGENDA_TODAY) is not None)
            await settle()
            assert h.playing == ("agenda", "sky")
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await native.close()


class Later:
    """The poller, which the harness's runner needs before it exists."""

    poller = None

    def entity(self, entity_id):
        return self.poller.entity(entity_id)


def agenda_rule():
    from director.rules import Rule

    return Rule.model_validate({**AGENDA_RULE, "id": "agenda", "source_id": "sky"})


async def _no_ha_fetch(*_args):
    raise AssertionError("no Home Assistant calendar is listed")


def account_patch(**changes) -> dict:
    return {"id": None, "kind": "caldav", "name": "Dav", "server": DAV, "username": USERNAME, "password": PASSWORD,
            "calendars": [{"url": CALENDAR, "name": "Home", "color": None}], **changes}


LINK_PATCH = {"id": None, "kind": "ics", "name": "Family", "url": LINK}


async def put_settings(client, *, version=None, **fields):
    current = await (await client.get("/api/settings")).json()
    body = {"settings_version": current["settings_version"] if version is None else version,
            "settings": {**current["settings"], **fields}}
    response = await client.put("/api/settings", json=body)
    return response.status, await response.text()


def services_with(tmp_path, monkeypatch, transport):
    from director.__main__ import build_services
    from director.clock import SystemClock

    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    cfg = _cfg(tmp_path)
    return build_services(cfg, _boot(cfg), SystemClock(), None, "1", environ={},
                          user_http=UserHttp(transport=transport))


async def test_the_director_reads_both_native_kinds_and_closes_their_workers(aiohttp_client, tmp_path, monkeypatch):
    report = multistatus(resource("/cal/home/standup.ics", around_today("Standup")))
    services = services_with(tmp_path, monkeypatch, Feeds(around_today("Holiday"), report))
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    poller = asyncio.create_task(services.agenda.run())
    try:
        status, _ = await put_settings(client, calendar_sources=[LINK_PATCH, account_patch()], rules=[AGENDA_RULE])
        assert status == 200
        await until(services.agenda, lambda: (entity := services.agenda.entity(AGENDA_TODAY)) is not None
                    and entity.state == "2")
        assert services.agenda.errors() == {}
    finally:
        poller.cancel()
        await asyncio.gather(poller, return_exceptions=True)
        await services.close()
    now = datetime.now().astimezone()
    for worker in (services.native.ics_worker, services.native.caldav_worker):
        with pytest.raises(CalendarFailed):
            await worker(b"", now, now + timedelta(days=1), now.tzinfo)


class Leaky:
    """Fails every request the worst way: with the secrets in the exception's text, or a refusal."""

    async def __call__(self, method, url, headers, body, max_body):
        if method == "GET":
            raise RuntimeError(f"{url} {headers}")
        return UserReply(401, str(url), {}, f"{PASSWORD} {headers}".encode())

    async def close(self):
        pass


async def test_secrets_never_reach_a_response_or_the_log(aiohttp_client, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    services = services_with(tmp_path, monkeypatch, Leaky())
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    poller = asyncio.create_task(services.agenda.run())
    bodies = {}
    try:
        sources = [LINK_PATCH, account_patch()]
        status, bodies["put"] = await put_settings(client, calendar_sources=sources, rules=[AGENDA_RULE])
        assert status == 200
        await settle()
        saved = json.loads(bodies["put"])["settings"]["calendar_sources"]
        status, bodies["422"] = await put_settings(client, calendar_sources=[
            saved[0], account_patch(id=saved[1]["id"], server=OTHER, password=None)])
        assert status == 422
        status, bodies["stale"] = await put_settings(client, version=0, calendar_sources=sources)
        assert status == 409
        other = {"id": None, "name": "Other", "url": "https://cam.example/x.m3u8", "crop": None}
        status, bodies["in use"] = await put_settings(client, sources=[other])
        assert status == 409 and "source_in_use" in bodies["in use"]
        for path in ("/api/settings", "/api/status", "/status"):
            bodies[path] = await (await client.get(path)).text()
        check = await client.post(CHECK_PATH, json={"server": DAV, "username": USERNAME, "source_id": saved[1]["id"]})
        assert check.status == 502
        bodies["check"] = await check.text()
    finally:
        poller.cancel()
        await asyncio.gather(poller, return_exceptions=True)
        await services.close()
    errors = json.loads(bodies["/api/status"])["calendar_errors"]
    assert sorted(errors.values()) == ["auth failed", "unreachable"]  # both really were fetched
    assert "RuntimeError" in caplog.text
    token = base64.b64encode(f"{USERNAME}:{PASSWORD}".encode()).decode()
    for where, text in {**bodies, "log": caplog.text}.items():
        assert "SENTINEL" not in text and token not in text, where
