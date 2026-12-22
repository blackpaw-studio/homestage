"""CalDAV discovery and today's events, against a scripted server behind the real ``UserHttp``."""

import pickle
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from director.agenda.caldav import CalDavCalendar, FoundCalendar, discover, events_in_report
from director.agenda.source import NATIVE_REASONS, CalendarFailed
from director.user_http import UserHttp
from tests.fake_caldav import (PASSWORD, USERNAME, FakeCalDav, collection, home_set, ics, multistatus, principal,
                               resource, response)

ICLOUD = "https://caldav.icloud.com"
PARTITION = "https://p42-caldav.icloud.com"
FASTMAIL = "https://caldav.fastmail.com"
DAV = "https://dav.example.com"
CALENDAR = f"{DAV}/cal/home/"

TZ = ZoneInfo("America/New_York")
START = datetime(2026, 12, 21, tzinfo=TZ)
END = datetime(2026, 12, 22, tzinfo=TZ)


def icloud_routes():
    return {
        ("PROPFIND", f"{ICLOUD}/.well-known/caldav"): (207, principal("/123/principal/")),
        ("PROPFIND", f"{ICLOUD}/123/principal/"): (207, home_set(f"{PARTITION}:443/123/calendars/")),
        ("PROPFIND", f"{PARTITION}/123/calendars/"): (207, multistatus(
            collection("/123/calendars/", calendar=False),
            collection("/123/calendars/home/", "Home", color="#FF2968FF"),
            collection("/123/calendars/tasks/", "Reminders", components=("VTODO",)),
            collection("/123/calendars/inbox/", calendar=False),
        )),
    }


def dav_routes(*collections):
    return {
        ("PROPFIND", f"{DAV}/.well-known/caldav"): (207, principal("/p/")),
        ("PROPFIND", f"{DAV}/p/"): (207, home_set("/cal/")),
        ("PROPFIND", f"{DAV}/cal/"): (207, multistatus(*collections)),
    }


@pytest.fixture
async def connect():
    made = []

    def make(routes):
        server = FakeCalDav(routes)
        made.append(UserHttp(transport=server))
        return made[-1], server

    yield make
    for http in made:
        await http.close()


async def in_process(body, start, end, tz):
    """Stands in for the worker process: the job and what goes into it have to survive pickling."""
    job, args = pickle.loads(pickle.dumps((events_in_report, (body, start, end, tz))))
    return job(*args)


def calendar_on(http, *, server=DAV, url=CALENDAR, password=PASSWORD, offload=in_process):
    return CalDavCalendar(http, id="acct/abc", server=server, username=USERNAME, password=password, url=url,
                          offload=offload)


async def refusal(awaitable) -> str:
    """The reason it failed, after checking that nothing secret is in the exception's text."""
    with pytest.raises(CalendarFailed) as caught:
        await awaitable
    text = "".join(traceback.format_exception(caught.value))
    assert "SENTINEL" not in text and "://" not in text and USERNAME not in text
    assert caught.value.reason in NATIVE_REASONS
    return caught.value.reason


async def events_of(http, **kwargs):
    return await calendar_on(http, **kwargs).fetch(START, END, TZ)


def report(*resources):
    return {("REPORT", CALENDAR): (207, multistatus(*resources))}


def timed(uid, summary, start="20261221T150000Z", end="20261221T160000Z", *extra):
    return ics(f"UID:{uid}", f"SUMMARY:{summary}", f"DTSTART:{start}", f"DTEND:{end}", *extra)


async def test_icloud_discovery_follows_the_home_set_to_its_partition_host(connect):
    http, server = connect(icloud_routes())

    found = await discover(http, ICLOUD, USERNAME, PASSWORD)

    assert found == (FoundCalendar(f"{PARTITION}/123/calendars/home/", "Home", "#ff2968"),)
    assert [(method, url, headers["Depth"]) for method, url, headers, _ in server.sent] == [
        ("PROPFIND", f"{ICLOUD}/.well-known/caldav", "0"),
        ("PROPFIND", f"{ICLOUD}/123/principal/", "0"),
        ("PROPFIND", f"{PARTITION}/123/calendars/", "1"),
    ]


async def test_fastmail_discovery_follows_the_well_known_redirect(connect):
    home = f"{FASTMAIL}/dav/calendars/user/me@fastmail.com/"
    http, _ = connect({
        ("PROPFIND", f"{FASTMAIL}/.well-known/caldav"): (301, b"", {"Location": "/dav/calendars"}),
        ("PROPFIND", f"{FASTMAIL}/dav/calendars"): (207, principal("/dav/principals/user/me@fastmail.com/")),
        ("PROPFIND", f"{FASTMAIL}/dav/principals/user/me@fastmail.com/"): (207, home_set(home)),
        ("PROPFIND", home): (207, multistatus(collection("abc-123/", "Personal", color="#0252D4"))),
    })

    found = await discover(http, FASTMAIL, USERNAME, PASSWORD)

    assert found == (FoundCalendar(f"{home}abc-123/", "Personal", "#0252d4"),)


async def test_fastmail_discovery_falls_back_to_the_dav_path(connect):
    http, _ = connect({
        ("PROPFIND", f"{FASTMAIL}/dav/"): (207, principal("/dav/p/")),
        ("PROPFIND", f"{FASTMAIL}/dav/p/"): (207, home_set("/dav/c/")),
        ("PROPFIND", f"{FASTMAIL}/dav/c/"): (207, multistatus(collection("/dav/c/one/", "One"))),
    })

    found = await discover(http, FASTMAIL, USERNAME, PASSWORD)

    assert [c.url for c in found] == [f"{FASTMAIL}/dav/c/one/"]


async def test_discovery_falls_back_to_the_address_that_was_typed(connect):
    typed = f"{DAV}/remote.php/dav/"
    routes = dav_routes(collection("/cal/home/", "Home"))
    del routes[("PROPFIND", f"{DAV}/.well-known/caldav")]
    routes[("PROPFIND", typed)] = (207, principal("/p/"))
    http, _ = connect(routes)

    assert [c.url for c in await discover(http, typed, USERNAME, PASSWORD)] == [CALENDAR]


async def test_a_wrong_password_is_reported_after_one_attempt(connect):
    http, server = connect(icloud_routes())

    assert await refusal(discover(http, ICLOUD, USERNAME, "SENTINEL-wrong")) == "auth failed"
    assert len(server.sent) == 1


async def test_a_server_that_is_not_caldav_is_reported(connect):
    http, _ = connect({("PROPFIND", f"{DAV}/"): (200, b"<html></html>")})

    assert await refusal(discover(http, f"{DAV}/", USERNAME, PASSWORD)) == "not a calendar"


@pytest.mark.parametrize(("home", "reason"), [
    ("https://evil.example/cal/", "redirected to another server"),
    ("http://dav.example.com/cal/", "address not allowed"),
])
async def test_a_home_set_elsewhere_is_refused_without_sending_credentials(connect, home, reason):
    routes = dav_routes()
    routes[("PROPFIND", f"{DAV}/p/")] = (207, home_set(home))
    http, server = connect(routes)

    assert await refusal(discover(http, DAV, USERNAME, PASSWORD)) == reason
    assert all(url.startswith(f"{DAV}/") for url in server.urls)


async def test_calendars_the_password_may_not_reach_are_not_offered(connect):
    http, _ = connect(dav_routes(
        collection("https://evil.example/cal/a/", "Elsewhere"),
        collection("http://dav.example.com/cal/b/", "Plain"),
        collection("/cal/home/", "Home"),
    ))

    assert [c.name for c in await discover(http, DAV, USERNAME, PASSWORD)] == ["Home"]


async def test_a_calendar_without_a_name_colour_or_component_list_is_still_offered(connect):
    http, _ = connect(dav_routes(
        collection("/cal/team%20events/", color="rebeccapurple", components=None)))

    found = await discover(http, DAV, USERNAME, PASSWORD)

    assert [(c.name, c.color) for c in found] == [("team events", None)]


async def test_todays_events_come_from_a_time_range_report(connect):
    http, server = connect(report(
        resource("/cal/home/a.ics", timed("a", "Standup", "20261201T140000Z", "20261201T141500Z",
                                          "RRULE:FREQ=WEEKLY;BYDAY=MO")),
        resource("/cal/home/b.ics", timed("b", "Tomorrow", "20261222T150000Z", "20261222T160000Z")),
    ))

    events = await events_of(http)

    assert [(e.summary, e.start) for e in events] == [("Standup", datetime(2026, 12, 21, 9, tzinfo=TZ))]
    (method, url, headers, body), = server.sent
    assert (method, url, headers["Depth"]) == ("REPORT", CALENDAR, "1")
    # A day of slack on each side, in UTC: 2026-12-20 and 2026-12-23 at New York midnight.
    assert b'<c:time-range start="20261220T050000Z" end="20261223T050000Z"/>' in body


async def test_the_report_is_read_by_the_offload_it_was_given(connect):
    http, _ = connect(report(resource("/cal/home/a.ics", timed("a", "Lunch"))))
    given = []

    async def offload(body, start, end, tz):
        given.append((b"SUMMARY:Lunch" in body, start, end, tz))
        return ()

    assert await events_of(http, offload=offload) == ()
    assert given == [(True, START, END, TZ)]


async def test_one_unreadable_resource_does_not_drop_the_others(connect):
    http, _ = connect(report(
        resource("/cal/home/bad.ics", "not a calendar at all"),
        response("/cal/home/empty.ics", "<d:getetag>1</d:getetag>"),
        resource("/cal/home/a.ics", timed("a", "Lunch")),
    ))

    assert [e.summary for e in await events_of(http)] == ["Lunch"]


async def test_nothing_readable_is_an_error_rather_than_an_empty_day(connect):
    http, _ = connect(report(resource("/cal/home/bad.ics", "not a calendar at all")))

    assert await refusal(events_of(http)) == "not a calendar"


async def test_a_day_with_no_events_is_empty(connect):
    http, _ = connect(report())

    assert await events_of(http) == ()


async def test_event_text_that_mentions_a_doctype_is_read_normally(connect):
    http, _ = connect(report(resource("/cal/home/a.ics", timed(
        "a", "Invite", "20261221T150000Z", "20261221T160000Z",
        "DESCRIPTION:<!DOCTYPE HTML><html></html>"))))

    assert [e.summary for e in await events_of(http)] == ["Invite"]


_BOMB = ('<?xml version="1.0"?><!-- c --> <!DOCTYPE d [<!ENTITY a "SENTINEL">]>'
         '<d:multistatus xmlns:d="DAV:">&a;</d:multistatus>')


@pytest.mark.parametrize("body", [_BOMB.encode(), _BOMB.encode("utf-16"), b"<d:multistatus", b"<html/>"],
                         ids=["doctype", "utf-16 doctype", "truncated", "not multistatus"])
async def test_xml_with_a_dtd_or_that_is_no_dav_answer_is_refused(connect, body):
    http, _ = connect({("REPORT", CALENDAR): (207, body)})

    assert await refusal(events_of(http)) == "not a calendar"


@pytest.mark.parametrize(("status", "reason"), [
    (401, "auth failed"), (403, "auth failed"), (404, "not found"), (500, "unreachable"),
])
async def test_a_refused_report_says_why(connect, status, reason):
    http, _ = connect({("REPORT", CALENDAR): (status, b"SENTINEL")})

    assert await refusal(events_of(http)) == reason


async def test_a_stored_calendar_on_another_host_gets_no_credentials(connect):
    http, server = connect({})

    assert await refusal(events_of(http, url="https://evil.example/cal/")) == "redirected to another server"
    assert server.sent == []
