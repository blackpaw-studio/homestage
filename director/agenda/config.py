"""The native calendars in settings (`calendar_sources`): ICS links and CalDAV accounts.

Stored types, the PUT patch shapes, their checks and their wire and file forms. A link and a password are
secrets: they stay out of reprs, error messages and the wire shape. `director.settings` delegates here, so
this module must not import it.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated, ClassVar, Literal
from urllib.parse import SplitResult, urlsplit

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, StringConstraints

from director.rules import MAX_NAME_LENGTH, MAX_URL_LENGTH, SlugId

MAX_CALENDARS = 10  # across Home Assistant entities, links and ticked CalDAV calendars
LIMIT_HELP = f"at most {MAX_CALENDARS} calendars"
CALENDAR_ID_CHARS = 12
MAX_USERNAME_LENGTH = 255
ICLOUD_SERVER_HOST = "caldav.icloud.com"
ICLOUD_HOST_SUFFIX = ".icloud.com"
_COLOR = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})")


# ---- stored types -----------------------------------------------------------------------------


@dataclass(frozen=True)
class IcsLink:
    kind: ClassVar[str] = "ics"
    id: str
    name: str
    url: str = field(repr=False)


@dataclass(frozen=True)
class PickedCalendar:
    """One ticked calendar of a CalDAV account."""

    id: str
    url: str
    name: str
    color: str | None = None


@dataclass(frozen=True)
class CalDavAccount:
    kind: ClassVar[str] = "caldav"
    id: str
    name: str
    server: str
    username: str
    password: str = field(repr=False)
    calendars: tuple[PickedCalendar, ...] = ()


CalendarSourceConfig = IcsLink | CalDavAccount


# ---- PUT shapes -------------------------------------------------------------------------------


_Text = Annotated[StrictStr, StringConstraints(strip_whitespace=True)]
_Label = Annotated[StrictStr, StringConstraints(strip_whitespace=True, max_length=MAX_NAME_LENGTH)]
_Username = Annotated[StrictStr, StringConstraints(strip_whitespace=True, min_length=1,
                                                   max_length=MAX_USERNAME_LENGTH, pattern=r"^[^:\x00-\x1f]*$")]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class IcsLinkPatch(_Model):
    """`url` is write-only: absent or null keeps the stored link. `host` and `url_set` are what GET returns in
    its place; they are accepted so a GET body can be sent straight back, and ignored."""

    id: SlugId | None = None
    kind: Literal["ics"]
    name: _Label = ""
    url: _Text | None = Field(default=None, repr=False)
    host: StrictStr | None = None
    url_set: StrictBool | None = None


class PickedCalendarPatch(_Model):
    id: StrictStr | None = None  # derived from the URL; accepted and ignored
    url: _Text
    name: _Text = ""
    color: StrictStr | None = None


class CalDavAccountPatch(_Model):
    """`password` is write-only: absent or null keeps the stored one while the server and username are
    unchanged. `password_set` is accepted and ignored."""

    id: SlugId | None = None
    kind: Literal["caldav"]
    name: _Label = ""
    server: _Text
    username: _Username
    password: StrictStr | None = Field(default=None, repr=False)
    password_set: StrictBool | None = None
    calendars: tuple[PickedCalendarPatch, ...]


CalendarSourcePatch = Annotated[IcsLinkPatch | CalDavAccountPatch, Field(discriminator="kind")]
CALENDAR_TAGS = frozenset({"ics", "caldav"})


# ---- checks -----------------------------------------------------------------------------------


def _url_parts(url: str) -> SplitResult | None:
    """None unless `url` is one well-formed URL with a plain host. Never raises: a ValueError from urllib
    can quote part of a secret."""
    if len(url) > MAX_URL_LENGTH or "\\" in url or any(ch.isspace() or not ch.isprintable() for ch in url):
        return None
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018  (raises on a malformed port)
    except ValueError:
        return None
    host = parts.hostname
    return parts if host and "%" not in host else None


def _link_url(url: str) -> str | None:
    """The link to fetch (`webcal:` is https), or None when it isn't one."""
    scheme, _, rest = url.partition(":")
    fetchable = f"https:{rest}" if scheme.lower() == "webcal" else url
    parts = _url_parts(fetchable)
    return fetchable if parts is not None and parts.scheme in ("http", "https") else None


def _https_host(url: str) -> str | None:
    """The host of an https URL that is safe to echo (no userinfo), else None."""
    parts = _url_parts(url)
    if parts is None or parts.scheme != "https" or "@" in parts.netloc or not parts.netloc.isascii():
        return None
    return parts.hostname


def _credentials_may_reach(host: str, server_host: str) -> bool:
    """Whether an account on `server_host` may send its password to `host`: that host only, except that
    iCloud serves calendars from partition hosts."""
    # TODO(integrator): use director.net_policy.credential_hosts_for(server) once Step 1 is merged.
    if server_host == ICLOUD_SERVER_HOST and host.endswith(ICLOUD_HOST_SUFFIX):
        return True
    return host == server_host


def _check_link(patch: IcsLinkPatch, source_id: str, saved: CalendarSourceConfig | None, prefix: str,
                errors: dict[str, str]) -> IcsLink | None:
    if patch.url is None and isinstance(saved, IcsLink):
        return IcsLink(id=source_id, name=patch.name, url=saved.url)
    if not patch.url:
        errors[f"{prefix}.url"] = "paste the calendar link"
        return None
    url = _link_url(patch.url)
    if url is None:
        errors[f"{prefix}.url"] = "must be an http(s) or webcal link"
        return None
    return IcsLink(id=source_id, name=patch.name, url=url)


def _check_password(patch: CalDavAccountPatch, saved: CalendarSourceConfig | None, prefix: str,
                    errors: dict[str, str]) -> str | None:
    """A stored password never follows to another server or username."""
    if patch.password:
        return patch.password
    if patch.password is None and isinstance(saved, CalDavAccount):
        if (saved.server, saved.username) == (patch.server, patch.username):
            return saved.password
        errors[f"{prefix}.password"] = "type the password again: the server or username changed"
        return None
    errors[f"{prefix}.password"] = "enter the password"
    return None


def _check_picks(picks: tuple[PickedCalendarPatch, ...], server_host: str | None, prefix: str,
                 errors: dict[str, str]) -> tuple[PickedCalendar, ...]:
    urls = tuple(p.url for p in picks)
    for i, url in enumerate(urls):
        host = _https_host(url)
        if host is None:
            errors[f"{prefix}.{i}.url"] = "must be an https URL"
        elif server_host is not None and not _credentials_may_reach(host, server_host):
            errors[f"{prefix}.{i}.url"] = "is on a different host than the server"
        elif url in urls[:i]:
            errors[f"{prefix}.{i}.url"] = "already listed"
    return tuple(PickedCalendar(id=hashlib.sha256(p.url.encode()).hexdigest()[:CALENDAR_ID_CHARS], url=p.url,
                                name=p.name[:MAX_NAME_LENGTH],
                                color=p.color if p.color and _COLOR.fullmatch(p.color) else None)
                 for p in picks if _https_host(p.url) is not None)


def _check_account(patch: CalDavAccountPatch, source_id: str, saved: CalendarSourceConfig | None, prefix: str,
                   errors: dict[str, str]) -> CalDavAccount | None:
    server_host = _https_host(patch.server)
    if server_host is None:
        errors[f"{prefix}.server"] = "must be an https URL, without a username or password in it"
    password = _check_password(patch, saved, prefix, errors)
    calendars = _check_picks(patch.calendars, server_host, f"{prefix}.calendars", errors)
    if server_host is None or password is None:
        return None
    return CalDavAccount(id=source_id, name=patch.name, server=patch.server, username=patch.username,
                         password=password, calendars=calendars)


def check_calendar_sources(patches: Sequence[IcsLinkPatch | CalDavAccountPatch], ids: Sequence[str],
                           saved: tuple[CalendarSourceConfig, ...],
                           errors: dict[str, str]) -> tuple[CalendarSourceConfig, ...]:
    """The patched sources under their assigned `ids`, keeping `saved` secrets where the patch omits them.
    Problems go into `errors` by field path; the result only counts when it stays empty."""
    by_id: Mapping[str, CalendarSourceConfig] = {s.id: s for s in saved}

    def checked(i: int, patch: IcsLinkPatch | CalDavAccountPatch, source_id: str) -> CalendarSourceConfig | None:
        prefix = f"calendar_sources.{i}"
        previous = None if patch.id is None else by_id.get(patch.id)
        if isinstance(patch, IcsLinkPatch):
            return _check_link(patch, source_id, previous, prefix, errors)
        return _check_account(patch, source_id, previous, prefix, errors)

    results = (checked(i, patch, sid) for i, (patch, sid) in enumerate(zip(patches, ids)))
    return tuple(source for source in results if source is not None)


def count_calendars(sources: tuple[CalendarSourceConfig, ...]) -> int:
    return sum(len(s.calendars) if isinstance(s, CalDavAccount) else 1 for s in sources)


# ---- wire and file forms ----------------------------------------------------------------------


def _picked_dict(calendar: PickedCalendar) -> dict:
    return {"id": calendar.id, "url": calendar.url, "name": calendar.name, "color": calendar.color}


def source_to_file(source: CalendarSourceConfig) -> dict:
    """The settings-file shape, secrets included. Never send it to a client."""
    base = {"id": source.id, "kind": source.kind, "name": source.name}
    if isinstance(source, IcsLink):
        return {**base, "url": source.url}
    return {**base, "server": source.server, "username": source.username, "password": source.password,
            "calendars": [_picked_dict(c) for c in source.calendars]}


def source_to_wire(source: CalendarSourceConfig) -> dict:
    """What a client sees: a link shows only its host, a password only that it is set."""
    data = source_to_file(source)
    if isinstance(source, IcsLink):
        del data["url"]
        return {**data, "host": urlsplit(source.url).hostname, "url_set": True}
    del data["password"]
    return {**data, "password_set": True}
