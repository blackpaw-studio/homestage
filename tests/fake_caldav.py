"""A CalDAV server as a ``UserHttp`` transport: scripted replies by (method, URL), with a request log."""

from __future__ import annotations

import base64
from xml.sax.saxutils import escape

from director.user_http import UserReply

USERNAME = "me@example.com"
PASSWORD = "SENTINEL-app-password"
BASIC = "Basic " + base64.b64encode(f"{USERNAME}:{PASSWORD}".encode()).decode()

_NS = 'xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:a="http://apple.com/ns/ical/"'


def multistatus(*responses: str) -> bytes:
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<d:multistatus {_NS}>{"".join(responses)}</d:multistatus>'.encode()


def response(href: str, props: str, *, missing: str = "") -> str:
    """One ``<response>``; ``missing`` props come back in a 404 propstat, as servers report them."""
    absent = f"<d:propstat><d:prop>{missing}</d:prop><d:status>HTTP/1.1 404 Not Found</d:status></d:propstat>"
    return (f"<d:response><d:href>{escape(href)}</d:href>"
            f"<d:propstat><d:prop>{props}</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>"
            f"{absent if missing else ''}</d:response>")


def principal(href: str) -> bytes:
    return multistatus(response("/", f"<d:current-user-principal><d:href>{href}</d:href></d:current-user-principal>"))


def home_set(href: str) -> bytes:
    return multistatus(response("/p/", f"<c:calendar-home-set><d:href>{href}</d:href></c:calendar-home-set>"))


def collection(href: str, name: str | None = None, *, color: str | None = None,
               components: tuple[str, ...] | None = ("VEVENT",), calendar: bool = True) -> str:
    props = f"<d:resourcetype><d:collection/>{'<c:calendar/>' if calendar else ''}</d:resourcetype>"
    if name is not None:
        props += f"<d:displayname>{escape(name)}</d:displayname>"
    if color is not None:
        props += f"<a:calendar-color>{color}</a:calendar-color>"
    if components is not None:
        comps = "".join(f'<c:comp name="{c}"/>' for c in components)
        props += f"<c:supported-calendar-component-set>{comps}</c:supported-calendar-component-set>"
    return response(href, props)


def resource(href: str, data: str) -> str:
    """A REPORT row carrying one iCalendar object, in CDATA as iCloud sends it."""
    return response(href, f"<c:calendar-data><![CDATA[{data}]]></c:calendar-data>")


def ics(*lines: str) -> str:
    return "\r\n".join(("BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN", "BEGIN:VEVENT", *lines,
                        "END:VEVENT", "END:VCALENDAR", ""))


class FakeCalDav:
    """Routes are ``(method, url) -> (status, body)`` or ``(status, body, headers)``. Anything else is 404,
    and a request without the right password is 401."""

    def __init__(self, routes: dict[tuple[str, str], tuple]) -> None:
        self.routes = routes
        self.sent: list[tuple[str, str, dict, bytes]] = []

    async def __call__(self, method, url, headers, body, max_body) -> UserReply:
        self.sent.append((method, str(url), dict(headers), body or b""))
        if headers.get("Authorization") != BASIC:
            return UserReply(401, str(url), {}, b"")
        status, content, *extra = self.routes.get((method, str(url)), (404, b""))
        return UserReply(status, str(url), extra[0] if extra else {}, content)

    async def close(self) -> None:
        pass

    @property
    def urls(self) -> list[str]:
        return [url for _, url, _, _ in self.sent]
