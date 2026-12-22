"""CalDAV accounts: finding their calendars, and reading one calendar's events as a ``CalendarSource``.

Every request carries the password, so ``UserHttp`` holds each hop, discovered hrefs included, to https and
to the hosts the server's credentials may reach.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Awaitable, Callable, Collection, Hashable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo

from yarl import URL

from director.agenda.caldav_xml import APPLE, CALDAV, DAV, Resource, calendar_query, parse_multistatus, propfind
from director.agenda.events import Event
from director.agenda.ical import expand
from director.agenda.source import CalendarFailed
from director.net_policy import credential_hosts_for, credentials_may_reach
from director.user_http import Request, UserHttp, UserReply

POLL_S = 300.0
STALE_S = 900.0
TIMEOUT_S = 20.0
MAX_REPLY_BYTES = 5 * 1024 * 1024
_SLACK = timedelta(days=1)  # asked for around the window, for servers that read all-day or floating times as UTC
_MAX_HOME_SETS = 4
_FALLBACK_PATHS = {"caldav.fastmail.com": "/dav/"}  # where to look if neither usual address answers
_COLOR = re.compile(r"(#[0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?")  # Apple appends an alpha byte

# Runs ``events_in_report`` off the event loop: (body, start, end, tz), the shape of a capped expansion worker.
Offload = Callable[[bytes, datetime, datetime, tzinfo], Awaitable[tuple[Event, ...]]]


@dataclass(frozen=True)
class FoundCalendar:
    url: str = field(repr=False)
    name: str
    color: str | None  # "#rrggbb"


class _Unauthorized(CalendarFailed):
    """The password was rejected: trying other addresses would only repeat a failed login."""


@dataclass(frozen=True)
class _Account:
    http: UserHttp
    hosts: Collection[str] = field(repr=False)
    authorization: str = field(repr=False)

    async def send(self, method: str, url: str, depth: str, body: bytes) -> UserReply:
        """The 207 reply; anything else is a ``CalendarFailed``."""
        headers = {"Authorization": self.authorization, "Depth": depth,
                   "Content-Type": "application/xml; charset=utf-8"}
        reply = await self.http.send(Request(method, url, headers, body), MAX_REPLY_BYTES, TIMEOUT_S, self.hosts)
        if reply.status == 401:
            raise _Unauthorized("auth failed")
        if reply.status != 207:
            raise CalendarFailed(_reason(reply.status))
        return reply

    async def propfind(self, url: str, depth: str, *props: str) -> tuple[str, tuple[Resource, ...]]:
        """The URL that answered, which the answer's hrefs are relative to, and its resources."""
        reply = await self.send("PROPFIND", url, depth, propfind(*props))
        return reply.url, parse_multistatus(reply.body)


def _account(http: UserHttp, server: str, username: str, password: str) -> _Account:
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    return _Account(http, credential_hosts_for(server), f"Basic {token}")


def _reason(status: int) -> str:
    if status == 403:
        return "auth failed"
    if status in (404, 410):
        return "not found"
    return "unreachable" if status == 429 or status >= 500 else "not a calendar"


async def discover(http: UserHttp, server: str, username: str, password: str) -> tuple[FoundCalendar, ...]:
    """The account's calendars that hold events. Raises ``CalendarFailed``."""
    account = _account(http, server, username, password)
    principal = await _principal(account, server)
    url, resources = await account.propfind(principal, "0", "c:calendar-home-set")
    homes = _links(url, resources, f"{CALDAV}calendar-home-set")
    if not homes:
        raise CalendarFailed("not a calendar")
    found: dict[str, FoundCalendar] = {}
    for home in homes[:_MAX_HOME_SETS]:
        url, resources = await account.propfind(
            home, "1", "d:resourcetype", "d:displayname", "a:calendar-color", "c:supported-calendar-component-set")
        calendars = (_calendar(url, resource, account.hosts) for resource in resources)
        found |= {calendar.url: calendar for calendar in calendars if calendar is not None}
    return tuple(found.values())


async def _principal(account: _Account, server: str) -> str:
    """The current user's principal URL, from the first candidate address that names one."""
    failures: list[CalendarFailed] = []
    for candidate in _candidates(server):
        try:
            url, resources = await account.propfind(candidate, "0", "d:current-user-principal")
            links = _links(url, resources, f"{DAV}current-user-principal")
            if not links:
                raise CalendarFailed("not a calendar")
            return links[0]
        except _Unauthorized:
            raise
        except CalendarFailed as failed:
            if failed.reason == "timed out":
                raise
            failures.append(failed)
    raise failures[1]  # what went wrong at the address the user typed


def _candidates(server: str) -> tuple[str, ...]:
    """RFC 6764's well-known path, the address as typed, then a provider's known path."""
    try:
        url = URL(server)
        fallback = _FALLBACK_PATHS.get((url.host or "").rstrip("."))
        well_known = str(url.origin().with_path("/.well-known/caldav"))
    except ValueError:
        raise CalendarFailed("address not allowed") from None
    return (well_known, server, *((str(url.origin().with_path(fallback)),) if fallback else ()))


def _join(base: str, href: str) -> str | None:
    """``href`` resolved against ``base``, without userinfo; None if it isn't a usable address."""
    try:
        return str(URL(base).join(URL(href.strip())).with_user(None)) if href.strip() else None
    except ValueError:
        return None


def _links(base: str, resources: tuple[Resource, ...], prop: str) -> list[str]:
    """Every href inside ``prop``, resolved."""
    hrefs = (href.text or "" for resource in resources if prop in resource.props
             for href in resource.props[prop].findall(f"{DAV}href"))
    return [url for href in hrefs if (url := _join(base, href)) is not None]


def _calendar(base: str, resource: Resource, hosts: Collection[str]) -> FoundCalendar | None:
    """The resource as a calendar to offer, or None: not a calendar, no events, or out of the password's reach."""
    kind = resource.props.get(f"{DAV}resourcetype")
    if kind is None or kind.find(f"{CALDAV}calendar") is None:
        return None
    components = resource.props.get(f"{CALDAV}supported-calendar-component-set")  # absent means all of them
    if components is not None and not any(c.get("name", "").upper() == "VEVENT" for c in components):
        return None
    url = _join(base, resource.href)
    if url is None or URL(url).scheme != "https" or not credentials_may_reach(url, hosts):
        return None
    name = _text(resource, f"{DAV}displayname") or URL(url).path.rstrip("/").rsplit("/", 1)[-1] or "Calendar"
    color = _COLOR.fullmatch(_text(resource, f"{APPLE}calendar-color"))
    return FoundCalendar(url, name, color[1].lower() if color else None)


def _text(resource: Resource, prop: str) -> str:
    element = resource.props.get(prop)
    return "" if element is None else (element.text or "").strip()


def events_in_report(body: bytes, start: datetime, end: datetime, tz: tzinfo) -> tuple[Event, ...]:
    """The events in a calendar-query answer that overlap [start, end). One unreadable resource is skipped;
    if none can be read, that is a failure rather than an empty day. CPU-bound."""
    found = [_resource_events(data, start, end, tz)
             for resource in parse_multistatus(body) if (data := _text(resource, f"{CALDAV}calendar-data"))]
    readable = [events for events in found if events is not None]
    if found and not readable:
        raise CalendarFailed("not a calendar")
    return tuple(event for events in readable for event in events)


def _resource_events(data: str, start: datetime, end: datetime, tz: tzinfo) -> tuple[Event, ...] | None:
    try:
        return expand(data.encode(), start, end, tz)
    except CalendarFailed:
        return None


class CalDavCalendar:
    """One calendar of a CalDAV account. ``offload`` is required, so none runs without a cap by default."""

    poll_s = POLL_S
    stale_s = STALE_S
    native = True

    def __init__(self, http: UserHttp, *, id: str, server: str, username: str, password: str, url: str,
                 offload: Offload) -> None:
        self.id = id
        self._account = _account(http, server, username, password)
        self._url = url
        self._offload = offload

    async def fetch(self, start: datetime, end: datetime, tz: tzinfo) -> tuple[Event, ...]:
        reply = await self._account.send("REPORT", self._url, "1", calendar_query(start - _SLACK, end + _SLACK))
        return await self._offload(reply.body, start, end, tz)

    def signature(self) -> Hashable:
        return self.id  # nothing outside a settings change, which builds a new source, calls for a refetch
