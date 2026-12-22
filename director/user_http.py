"""HTTP for URLs a user typed in: calendar links and CalDAV servers.

Every hop is checked against ``net_policy`` (names by what they resolve to, so the checked address is the
one connected to), redirects are followed by hand, credentials travel only over https and never leave their
hosts, and every failure is a ``CalendarFailed`` with a fixed reason: never a URL, a credential or a body.
"""

from __future__ import annotations

import asyncio
import base64
import socket
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Protocol

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult
from aiohttp.resolver import DefaultResolver
from yarl import URL

from director.agenda.source import CalendarFailed
from director.app_icons.fetch import FetchFailed, read_capped
from director.net_policy import Allowed, address_allowed, check_user_url, credentials_may_reach

MAX_REDIRECTS = 3
REDIRECTS = frozenset({301, 302, 303, 307, 308})
_CREDENTIAL_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie"})


@dataclass(frozen=True)
class Request:
    method: str
    url: str = field(repr=False)  # a calendar link is itself a secret
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    body: bytes | None = field(default=None, repr=False)


@dataclass(frozen=True)
class UserReply:
    status: int
    url: str = field(repr=False)  # the URL that answered, after redirects; relative hrefs resolve on it
    headers: Mapping[str, str] = field(repr=False)  # case-insensitive from the real transport
    body: bytes = field(repr=False)


class Transport(Protocol):
    """One exchange, no redirects."""

    async def __call__(self, method: str, url: URL, headers: Mapping[str, str], body: bytes | None,
                       max_body: int) -> UserReply: ...

    async def close(self) -> None: ...


class UserHttp:
    def __init__(self, *, resolver: Callable[[], AbstractResolver] = DefaultResolver,
                 allowed: Allowed = address_allowed, transport: Transport | None = None) -> None:
        self._allowed = allowed
        self._transport = transport or _AiohttpTransport(resolver, allowed)
        self._closed = False

    async def send(self, request: Request, max_body: int, timeout_s: float,
                   credential_hosts: Collection[str]) -> UserReply:
        """The final reply, whatever its status. ``timeout_s`` covers all hops together. A request carrying
        credentials (a header, or userinfo in its URL) only ever goes to ``credential_hosts`` over https.
        Raises ``CalendarFailed``."""
        try:
            async with asyncio.timeout(timeout_s):
                return await self._follow(request, max_body, credential_hosts)
        except TimeoutError:
            raise CalendarFailed("timed out") from None
        except FetchFailed:
            raise CalendarFailed("too large") from None
        except aiohttp.ClientConnectorError as exc:
            refused = isinstance(exc.os_error, _AddressRefused)
            raise CalendarFailed("address not allowed" if refused else "unreachable") from None
        except (aiohttp.ClientError, OSError, ValueError):
            raise CalendarFailed("unreachable") from None

    async def close(self) -> None:
        """Final: a later send, or a later hop of one in flight, is refused rather than opening a new session."""
        self._closed = True
        await self._transport.close()

    async def _follow(self, request: Request, max_body: int, credential_hosts: Collection[str]) -> UserReply:
        headers = request.headers
        target, previous = request.url, None
        for _ in range(MAX_REDIRECTS + 1):
            url = self._checked(target, previous)
            if previous is None:
                headers = _with_link_credentials(url, headers)
            url = url.with_user(None)  # userinfo is never left for the transport, a redirect's least of all
            if any(name.lower() in _CREDENTIAL_HEADERS for name in headers):
                if url.scheme != "https":
                    raise CalendarFailed("address not allowed")
                if not credentials_may_reach(str(url), credential_hosts):
                    raise CalendarFailed("redirected to another server")
            if self._closed:
                raise CalendarFailed("unreachable")
            reply = await self._transport(request.method, url, headers, request.body, max_body)
            location = reply.headers.get("Location")
            if reply.status not in REDIRECTS or not location:
                return reply
            target, previous = str(url.join(URL(location))), url
        raise CalendarFailed("unreachable")

    def _checked(self, target: str, previous: URL | None) -> URL:
        if check_user_url(target, https_only=False, allowed=self._allowed) is not None:
            raise CalendarFailed("address not allowed")
        url = URL(target)
        if previous is not None and previous.scheme == "https" and url.scheme != "https":
            raise CalendarFailed("address not allowed")
        return url


def _with_link_credentials(url: URL, headers: Mapping[str, str]) -> Mapping[str, str]:
    """``headers`` plus Basic auth for the URL's userinfo, if it has any."""
    if url.raw_user is None and url.raw_password is None:
        return headers
    if any(name.lower() == "authorization" for name in headers):
        raise ValueError("two sets of credentials")
    token = base64.b64encode(f"{url.user or ''}:{url.password or ''}".encode()).decode()
    return {**headers, "Authorization": f"Basic {token}"}


class _AddressRefused(OSError):
    """A name resolved to somewhere it may not go. An OSError so aiohttp reports it as a connect error."""


class _GuardedResolver(AbstractResolver):
    """Refuses a host if any of its answers is disallowed. aiohttp connects to what this returns, so there
    is no second lookup for DNS rebinding to win."""

    def __init__(self, inner: AbstractResolver, scheme: str, allowed: Allowed) -> None:
        self._inner, self._scheme, self._allowed = inner, scheme, allowed

    async def resolve(self, host: str, port: int = 0,
                      family: socket.AddressFamily = socket.AF_INET) -> list[ResolveResult]:
        answers = await self._inner.resolve(host, port, family)
        if not answers or not all(self._allowed(answer["host"], self._scheme) for answer in answers):
            raise _AddressRefused("address not allowed")
        return answers

    async def close(self) -> None:
        await self._inner.close()


class _AiohttpTransport:
    """One lazy session per scheme, because what a name may resolve to depends on the scheme. No cookies,
    and no proxy from the environment: a proxy would do its own resolving."""

    def __init__(self, resolver: Callable[[], AbstractResolver], allowed: Allowed) -> None:
        self._resolver, self._allowed = resolver, allowed
        self._sessions: dict[str, tuple[aiohttp.ClientSession, _GuardedResolver]] = {}

    async def __call__(self, method: str, url: URL, headers: Mapping[str, str], body: bytes | None,
                       max_body: int) -> UserReply:
        async with self._session(url.scheme).request(method, url, headers=headers, data=body,
                                                      allow_redirects=False) as resp:
            content = await read_capped(resp.content, max_body)
            return UserReply(resp.status, str(url), resp.headers.copy(), content)

    async def close(self) -> None:
        sessions, self._sessions = self._sessions, {}
        for session, resolver in sessions.values():
            await session.close()
            await resolver.close()

    def _session(self, scheme: str) -> aiohttp.ClientSession:
        if scheme not in self._sessions:
            resolver = _GuardedResolver(self._resolver(), scheme, self._allowed)
            session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(resolver=resolver, use_dns_cache=False),
                cookie_jar=aiohttp.DummyCookieJar(),
                timeout=aiohttp.ClientTimeout(total=None, sock_connect=None),  # send() holds the deadline
            )
            self._sessions[scheme] = (session, resolver)
        return self._sessions[scheme][0]
