"""The XML CalDAV speaks (RFC 4791 subset): two request bodies and the 207 multistatus answer. Pure.

A server's answer is untrusted. One with a DTD is refused before the parser sees it, so it can declare no
entities.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from xml.etree import ElementTree

from director.agenda.source import CalendarFailed

DAV = "{DAV:}"
CALDAV = "{urn:ietf:params:xml:ns:caldav}"
APPLE = "{http://apple.com/ns/ical/}"

_NAMESPACES = 'xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:a="http://apple.com/ns/ical/"'
# A DTD can only come before the root element, after nothing but space, comments and processing
# instructions. Looking only there leaves event text that mentions "<!DOCTYPE" alone.
_DTD = re.compile(r"\A(?:\s|<\?.*?\?>|<!--.*?-->)*+<!", re.DOTALL)


@dataclass(frozen=True)
class Resource:
    """One ``<response>``: its href and the properties that were found, by qualified tag."""

    href: str = field(repr=False)
    props: Mapping[str, ElementTree.Element] = field(repr=False)


def propfind(*props: str) -> bytes:
    """A PROPFIND body asking for ``props``, written as ``d:``/``c:``/``a:`` names."""
    wanted = "".join(f"<{name}/>" for name in props)
    return (f'<?xml version="1.0" encoding="utf-8"?><d:propfind {_NAMESPACES}>'
            f"<d:prop>{wanted}</d:prop></d:propfind>").encode()


def calendar_query(start: datetime, end: datetime) -> bytes:
    """A REPORT body for the events overlapping [start, end)."""
    first, last = (moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ") for moment in (start, end))
    return (
        f'<?xml version="1.0" encoding="utf-8"?><c:calendar-query {_NAMESPACES}>'
        "<d:prop><c:calendar-data/></d:prop>"
        '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
        f'<c:time-range start="{first}" end="{last}"/>'
        "</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>"
    ).encode()


def parse_multistatus(body: bytes) -> tuple[Resource, ...]:
    """Raises ``CalendarFailed("not a calendar")`` for anything but a UTF-8 multistatus without a DTD."""
    try:
        text = body.decode("utf-8-sig")
        if _DTD.match(text):
            raise CalendarFailed("not a calendar")
        root = ElementTree.fromstring(text)  # given text, the parser ignores any declared encoding
    except (ElementTree.ParseError, ValueError):
        raise CalendarFailed("not a calendar") from None
    if root.tag != f"{DAV}multistatus":
        raise CalendarFailed("not a calendar")
    return tuple(_resource(response) for response in root.findall(f"{DAV}response"))


def _resource(response: ElementTree.Element) -> Resource:
    props = {
        prop.tag: prop
        for propstat in response.findall(f"{DAV}propstat")
        if propstat.findtext(f"{DAV}status", "").split()[1:2] == ["200"]
        for holder in propstat.findall(f"{DAV}prop")
        for prop in holder
    }
    return Resource(response.findtext(f"{DAV}href", "").strip(), props)
