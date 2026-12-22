"""A calendar link (ICS/webcal feed) as a ``CalendarSource``.

The link is a secret: it goes to ``UserHttp`` and nowhere else. Downloads are conditional, and a body is
expanded once per day window, so an unchanged feed costs one 304. Expansion runs in one worker process
under a wall-clock cap, so a huge or hostile feed can neither hold the director's GIL nor run forever.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import multiprocessing
from collections.abc import Callable, Hashable, Mapping
from concurrent.futures import BrokenExecutor, Executor, ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Protocol

from director.agenda.events import Event
from director.agenda.ical import expand
from director.agenda.source import CalendarFailed
from director.clock import Clock
from director.net_policy import credential_hosts_for
from director.user_http import Request, UserHttp, UserReply

_LOGGER = logging.getLogger(__name__)

POLL_S = 900.0
STALE_S = 2700.0
MAX_FEED_BYTES = 5 * 1024 * 1024
FETCH_TIMEOUT_S = 30.0
# A 12k-event feed took up to 10 s on a heavily loaded host; this includes starting a new worker.
EXPAND_TIMEOUT_S = 30.0
MAX_DAY_EVENTS = 1000  # more than this in one day is not a real calendar, and copying it back would stall

_VALIDATORS = (("ETag", "If-None-Match"), ("Last-Modified", "If-Modified-Since"))
_STATUS_REASONS = {401: "auth failed", 403: "auth failed", 404: "not found", 410: "not found"}

Expand = Callable[[bytes, datetime, datetime, tzinfo], tuple[Event, ...]]


class Expander(Protocol):
    async def __call__(self, body: bytes, start: datetime, end: datetime, tz: tzinfo) -> tuple[Event, ...]: ...


def _spawn_pool() -> Executor:
    # Spawned, not forked: the director has threads, whose locks a forked child could inherit held.
    return ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"))


def _kill_pool(pool: Executor) -> None:
    # Python 3.12 has no public way to stop a job that is running (3.14 adds kill_workers).
    for process in list((getattr(pool, "_processes", None) or {}).values()):
        process.kill()
    pool.shutdown(wait=False, cancel_futures=True)


def _expand_bounded(expander: Expand, body: bytes, start: datetime, end: datetime,
                    tz: tzinfo) -> tuple[Event, ...]:
    """Runs in the worker."""
    events = expander(body, start, end, tz)
    if len(events) > MAX_DAY_EVENTS:
        raise CalendarFailed("too large")
    return events


class ExpansionWorker:
    """``expand`` in one worker process, one job at a time, shared by every source that needs it.

    A job that outlives the cap (or whose caller gives up) has its process killed, and the next job starts a
    new one. The cap starts when a job gets the worker, not while it waits for it. Call ``close`` on shutdown:
    it is final. Failures of the worker itself are logged by type only.
    """

    def __init__(self, *, clock: Clock, expand: Expand = expand, executor: Callable[[], Executor] = _spawn_pool,
                 kill: Callable[[Executor], None] = _kill_pool, timeout_s: float = EXPAND_TIMEOUT_S) -> None:
        self._clock, self._expand, self._new_pool, self._kill = clock, expand, executor, kill
        self._timeout_s = timeout_s
        self._pool: Executor | None = None
        self._closed = False
        self._lock = asyncio.Lock()

    async def __call__(self, body: bytes, start: datetime, end: datetime, tz: tzinfo) -> tuple[Event, ...]:
        async with self._lock:
            try:
                return await self._run(body, start, end, tz)
            except CalendarFailed as failed:
                raise CalendarFailed(failed.reason) from None  # without the worker's traceback
            except BrokenExecutor as error:  # the process died, most likely of running out of memory
                self._recycle()
                raise self._failed(error, "too large") from None
            except MemoryError as error:
                raise self._failed(error, "too large") from None
            except OSError as error:  # no process or semaphore to be had: nothing to do with the feed
                self._recycle()
                raise self._failed(error, "unreachable") from None
            except Exception as error:
                raise self._failed(error, "not a calendar") from None

    def close(self) -> None:
        self._closed = True
        self._recycle()

    def _recycle(self) -> None:
        """Kill the worker, if there is one; the next job starts another."""
        pool, self._pool = self._pool, None
        if pool is not None:
            self._kill(pool)

    def _failed(self, error: Exception, reason: str) -> CalendarFailed:
        if self._closed:  # the worker was killed under its job: expected on shutdown
            return CalendarFailed("unreachable")
        _LOGGER.warning("Calendar expansion failed (%s)", type(error).__name__)
        return CalendarFailed(reason)

    async def _run(self, body: bytes, start: datetime, end: datetime, tz: tzinfo) -> tuple[Event, ...]:
        if self._closed:
            raise CalendarFailed("unreachable")
        self._pool = self._pool or self._new_pool()
        job = asyncio.get_running_loop().run_in_executor(
            self._pool, _expand_bounded, self._expand, body, start, end, tz)
        timer = asyncio.ensure_future(self._clock.sleep(self._timeout_s))
        try:
            await asyncio.wait({job, timer}, return_when=asyncio.FIRST_COMPLETED)
            if not job.done():
                _LOGGER.warning("Calendar expansion took too long; stopping its worker")
                raise CalendarFailed("too large")
            return job.result()
        finally:
            timer.cancel()
            if not job.done():  # past the cap, or the caller was cancelled: the worker is still busy
                job.cancel()
                self._recycle()


@dataclass(frozen=True)
class _Feed:
    """The last body that expanded, what to revalidate it with, and what it held in one window."""

    body: bytes
    validators: Mapping[str, str]  # conditional request headers
    digest: bytes
    window: tuple[datetime, datetime, tzinfo]
    events: tuple[Event, ...]


class IcsCalendar:
    poll_s = POLL_S
    stale_s = STALE_S
    native = True

    def __init__(self, source_id: str, url: str, http: UserHttp, expander: Expander) -> None:
        self.id = source_id
        self._url, self._http, self._expander = url, http, expander
        self._feed: _Feed | None = None
        self._lock = asyncio.Lock()

    def signature(self) -> Hashable:
        return hashlib.sha256(self._url.encode()).hexdigest()

    async def fetch(self, start: datetime, end: datetime, tz: tzinfo) -> tuple[Event, ...]:
        async with self._lock:
            last = self._feed
            body, validators = self._content(await self._download(last), last)
            digest, window = hashlib.sha256(body).digest(), (start, end, tz)
            if last is not None and (last.digest, last.window) == (digest, window):
                events = last.events
            else:
                events = await self._expander(body, start, end, tz)
            # Only now: a sign-in page or a broken download never displaces the last good body.
            self._feed = _Feed(body, validators, digest, window, events)
            return events

    async def _download(self, last: _Feed | None) -> UserReply:
        headers = {"Accept": "text/calendar, */*;q=0.1", **(last.validators if last else {})}
        return await self._http.send(Request("GET", self._url, headers), MAX_FEED_BYTES, FETCH_TIMEOUT_S,
                                     credential_hosts_for(self._url))

    def _content(self, reply: UserReply, last: _Feed | None) -> tuple[bytes, Mapping[str, str]]:
        if reply.status == 304 and last is not None:
            return last.body, last.validators
        if reply.status != 200:
            raise CalendarFailed(_STATUS_REASONS.get(reply.status, "unreachable"))
        return reply.body, {ask: reply.headers[name] for name, ask in _VALIDATORS if name in reply.headers}
