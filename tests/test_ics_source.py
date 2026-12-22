"""A calendar link: conditional downloads, one expansion per body and day, and a hard cap on expanding."""

import asyncio
import logging
import multiprocessing
import time
import traceback
from concurrent.futures import Executor, Future
from concurrent.futures.process import BrokenProcessPool
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from director.agenda.events import day_bounds
from director.agenda.ical import expand
from director.agenda.ics_source import (
    EXPAND_TIMEOUT_S,
    MAX_DAY_EVENTS,
    MAX_FEED_BYTES,
    ExpansionWorker,
    IcsCalendar,
)
from director.agenda.source import NATIVE_REASONS, CalendarFailed
from director.app_icons.fetch import FetchFailed
from director.user_http import UserHttp, UserReply
from tests.fakes import FakeClock, settle

NY = ZoneInfo("America/New_York")
DAY = date(2026, 12, 21)  # a Monday
LINK = "https://cal.example/SENTINEL/basic.ics"


def calendar(*events: tuple[str, str]) -> bytes:
    """One-hour events at 09:00 New York, as (summary, yyyymmdd)."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0"]
    for summary, day in events:
        lines += ["BEGIN:VEVENT", f"UID:{summary}", f"SUMMARY:{summary}", f"DTSTART;TZID=America/New_York:{day}T090000",
                  f"DTEND;TZID=America/New_York:{day}T100000", "END:VEVENT"]
    return "\r\n".join([*lines, "END:VCALENDAR"]).encode()


BOTH_DAYS = calendar(("Monday", "20261221"), ("Tuesday", "20261222"))
ETAG = {"ETag": '"v1"', "Last-Modified": "Mon, 21 Dec 2026 00:00:00 GMT"}


class Server:
    """A transport that answers in turn (the last answer repeats) and records the headers it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.asked: list[dict] = []
        self.urls: list[str] = []

    async def __call__(self, method, url, headers, body, max_body):
        self.asked.append(dict(headers))
        self.urls.append(str(url))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, BaseException):
            raise reply
        status, extra, content = reply
        return UserReply(status, str(url), extra, content)

    async def close(self):
        pass


class Expansions:
    """Expands inline, counting the calls."""

    def __init__(self):
        self.count = 0

    async def __call__(self, body, start, end, tz):
        self.count += 1
        return expand(body, start, end, tz)


class Workers(Executor):
    """A pool whose jobs finish only when a test says so, or at once when given a function to run them."""

    def __init__(self, run=False):
        self.run = run
        self.jobs: list[Future] = []
        self.killed = False

    def submit(self, fn, /, *args, **kwargs):
        future: Future = Future()
        if self.run:
            try:
                future.set_result(fn(*args, **kwargs))
            except Exception as error:
                future.set_exception(error)
        self.jobs.append(future)
        return future


def pool(*workers: Workers, clock, **kwargs) -> ExpansionWorker:
    """An ExpansionWorker that takes its pools from `workers`, in order."""
    spare = list(workers)

    def kill(executor):
        executor.killed = True

    return ExpansionWorker(clock=clock, executor=lambda: spare.pop(0), kill=kill, **kwargs)


def source(server, expander=None, url=LINK) -> IcsCalendar:
    return IcsCalendar("family", url, UserHttp(transport=server), expander or Expansions())


async def today(calendar_source, day=DAY) -> list[str]:
    return [e.summary for e in await calendar_source.fetch(*day_bounds(day, NY), NY)]


async def reason_for(calendar_source) -> str:
    with pytest.raises(CalendarFailed) as caught:
        await today(calendar_source)
    text = "".join(traceback.format_exception(caught.value))
    assert "SENTINEL" not in text and "://" not in text
    assert caught.value.reason in NATIVE_REASONS
    return caught.value.reason


def clock() -> FakeClock:
    return FakeClock(datetime(2026, 12, 21, 12, tzinfo=UTC))


async def test_an_unchanged_feed_still_yields_the_new_days_events():
    server = Server((200, ETAG, BOTH_DAYS), (304, {}, b""))
    feed = source(server)
    assert await today(feed) == ["Monday"]
    assert await today(feed, DAY + timedelta(days=1)) == ["Tuesday"]
    assert server.asked[1]["If-None-Match"] == ETAG["ETag"]
    assert server.asked[1]["If-Modified-Since"] == ETAG["Last-Modified"]


async def test_the_first_request_is_unconditional():
    server = Server((200, ETAG, BOTH_DAYS))
    await today(source(server))
    assert not {"If-None-Match", "If-Modified-Since"} & server.asked[0].keys()


async def test_an_unchanged_body_is_expanded_once_a_day_and_zone():
    expansions = Expansions()
    feed = source(Server((200, ETAG, BOTH_DAYS), (304, {}, b""), (200, {}, BOTH_DAYS)), expansions)
    for _ in range(3):
        assert await today(feed) == ["Monday"]
    assert expansions.count == 1
    await feed.fetch(*day_bounds(DAY, ZoneInfo("Europe/Paris")), ZoneInfo("Europe/Paris"))
    assert expansions.count == 2


async def test_a_changed_body_replaces_the_events():
    feed = source(Server((200, ETAG, BOTH_DAYS), (200, {}, calendar(("New", "20261221")))))
    assert await today(feed) == ["Monday"]
    assert await today(feed) == ["New"]


async def test_a_reply_that_is_not_a_calendar_keeps_the_last_good_body():
    server = Server((200, ETAG, BOTH_DAYS), (200, {"ETag": '"portal"'}, b"<html>Sign in</html>"), (304, {}, b""))
    feed = source(server)
    await today(feed)
    assert await reason_for(feed) == "not a calendar"
    assert await today(feed, DAY + timedelta(days=1)) == ["Tuesday"]
    assert server.asked[2]["If-None-Match"] == ETAG["ETag"]


@pytest.mark.parametrize("status, reason", [
    (401, "auth failed"), (403, "auth failed"), (404, "not found"), (410, "not found"), (500, "unreachable"),
    (503, "unreachable"), (204, "unreachable"), (304, "unreachable"),
])
async def test_an_error_status_is_a_fixed_reason(status, reason):
    assert await reason_for(source(Server((status, {}, b"SENTINEL")))) == reason


async def test_an_oversize_feed_is_refused():
    class Oversize(Server):
        async def __call__(self, method, url, headers, body, max_body):
            assert max_body == MAX_FEED_BYTES == 5 * 1024 * 1024
            raise FetchFailed("too big")

    assert await reason_for(source(Oversize())) == "too large"


async def test_userinfo_in_a_link_is_sent_as_basic_auth_over_https_only():
    server = Server((200, {}, BOTH_DAYS))
    await today(source(server, url="https://sam:SENTINEL@cal.example/feed.ics"))
    assert server.asked[0]["Authorization"].startswith("Basic ")
    assert server.urls == ["https://cal.example/feed.ics"]
    plain = Server((200, {}, BOTH_DAYS))
    assert await reason_for(source(plain, url="http://sam:SENTINEL@192.168.1.5/f")) == "address not allowed"
    assert plain.asked == []


async def test_the_link_is_never_logged_or_shown(caplog):
    caplog.set_level(logging.DEBUG)
    feed = source(Server((200, ETAG, BOTH_DAYS), OSError(f"cannot reach {LINK}")))
    await today(feed)
    assert await reason_for(feed) == "unreachable"
    assert "SENTINEL" not in caplog.text
    assert "SENTINEL" not in repr(feed) + repr(feed.signature())


def test_the_signature_follows_the_link():
    server = Server((200, {}, BOTH_DAYS))
    assert source(server).signature() == source(server).signature()
    assert source(server).signature() != source(server, url=LINK + "?v=2").signature()
    feed = source(server)
    assert (feed.id, feed.poll_s, feed.stale_s) == ("family", 900.0, 2700.0)


async def test_one_fetch_at_a_time_per_link():
    gate = asyncio.Event()

    class Slow(Server):
        async def __call__(self, *args):
            await gate.wait()
            return await super().__call__(*args)

    server = Slow((200, {}, BOTH_DAYS))
    expansions = Expansions()
    feed = source(server, expansions)
    both = asyncio.gather(today(feed), today(feed))
    await settle()
    gate.set()
    assert await both == [["Monday"], ["Monday"]]
    assert expansions.count == 1


# --- the expansion worker ---


async def test_an_expansion_that_runs_past_the_cap_fails_and_its_worker_is_replaced(caplog):
    time_, hung, fresh = clock(), Workers(), Workers(run=True)
    worker = pool(hung, fresh, clock=time_)
    feed = source(Server((200, ETAG, BOTH_DAYS), (200, ETAG, BOTH_DAYS)), worker)
    attempt = asyncio.ensure_future(reason_for(feed))
    await time_.advance(EXPAND_TIMEOUT_S - 1)
    assert not attempt.done() and not hung.killed
    await time_.advance(1)
    assert await attempt == "too large"
    assert hung.killed
    assert "took too long" in caplog.text and "SENTINEL" not in caplog.text
    assert await today(feed) == ["Monday"]  # a new worker, and nothing half-done was cached


async def test_the_cap_does_not_count_time_spent_waiting_for_the_worker():
    time_, workers = clock(), Workers()
    worker = pool(workers, clock=time_)
    bounds = day_bounds(DAY, NY)
    first = asyncio.ensure_future(worker(BOTH_DAYS, *bounds, NY))
    second = asyncio.ensure_future(worker(BOTH_DAYS, *bounds, NY))
    await time_.advance(EXPAND_TIMEOUT_S - 1)
    assert len(workers.jobs) == 1  # one at a time
    workers.jobs[0].set_result(())
    await time_.advance(EXPAND_TIMEOUT_S - 1)
    workers.jobs[1].set_result(())
    assert await first == () and await second == ()
    assert not workers.killed


async def test_a_cancelled_expansion_does_not_leave_its_worker_running():
    time_, hung = clock(), Workers()
    worker = pool(hung, clock=time_)
    attempt = asyncio.ensure_future(worker(BOTH_DAYS, *day_bounds(DAY, NY), NY))
    await settle()
    attempt.cancel()
    await asyncio.gather(attempt, return_exceptions=True)
    assert hung.killed


async def test_closing_is_final_for_queued_and_later_callers():
    hung, spare = Workers(), Workers(run=True)
    worker = pool(hung, spare, clock=clock())
    first, queued = (asyncio.ensure_future(reason_for(source(Server((200, {}, BOTH_DAYS)), worker))) for _ in range(2))
    await settle()
    worker.close()
    assert hung.killed
    hung.jobs[0].set_exception(BrokenProcessPool("killed"))  # what a killed process does to its job
    assert await first == await queued == "unreachable"
    assert await reason_for(source(Server((200, {}, BOTH_DAYS)), worker)) == "unreachable"
    assert spare.jobs == []


class Unstartable(Workers):
    """A pool that cannot start its process."""

    def submit(self, fn, /, *args, **kwargs):
        raise BlockingIOError("SENTINEL")


async def test_a_worker_that_cannot_start_is_not_blamed_on_the_feed(caplog):
    broken, fresh = Unstartable(), Workers(run=True)
    feed = source(Server((200, {}, BOTH_DAYS)), pool(broken, fresh, clock=clock()))
    assert await reason_for(feed) == "unreachable"
    assert "BlockingIOError" in caplog.text and "SENTINEL" not in caplog.text
    assert broken.killed
    assert await today(feed) == ["Monday"]


async def test_a_pool_that_cannot_be_created_is_reported_and_retried(caplog):
    attempts = []

    def none_to_be_had():
        attempts.append(1)
        raise OSError("SENTINEL no /dev/shm")

    feed = source(Server((200, {}, BOTH_DAYS)), ExpansionWorker(clock=clock(), executor=none_to_be_had))
    assert await reason_for(feed) == await reason_for(feed) == "unreachable"
    assert len(attempts) == 2
    assert "OSError" in caplog.text and "SENTINEL" not in caplog.text


@pytest.mark.parametrize("error, reason", [
    (BrokenProcessPool("died"), "too large"), (MemoryError(), "too large"),
    (RecursionError("SENTINEL"), "not a calendar"), (CalendarFailed("not a calendar"), "not a calendar"),
])
async def test_a_worker_that_fails_reports_a_fixed_reason_and_is_replaced(error, reason, caplog):
    broken, fresh = Workers(), Workers(run=True)
    worker = pool(broken, fresh, clock=clock())
    feed = source(Server((200, {}, BOTH_DAYS)), worker)
    attempt = asyncio.ensure_future(reason_for(feed))
    await settle()
    broken.jobs[0].set_exception(error)
    assert await attempt == reason
    assert broken.killed == isinstance(error, BrokenProcessPool)
    assert "SENTINEL" not in caplog.text
    if not isinstance(error, CalendarFailed):  # the feed's own fault is shown under it, not logged
        assert type(error).__name__ in caplog.text


async def test_a_day_with_absurdly_many_events_is_refused():
    body = calendar(*((f"e{n}", "20261221") for n in range(MAX_DAY_EVENTS + 1)))
    worker = pool(Workers(run=True), clock=clock())
    assert await reason_for(source(Server((200, {}, body)), worker)) == "too large"


@pytest.mark.timeout(60)  # starts two interpreters, slow on a loaded host
async def test_a_real_worker_process_expands_and_is_killed_past_the_cap():
    time_ = clock()
    worker = ExpansionWorker(clock=time_, expand=_hang_on_request)
    bounds = day_bounds(DAY, NY)
    try:
        assert [e.summary for e in await worker(BOTH_DAYS, *bounds, NY)] == ["Monday"]
        processes = multiprocessing.active_children()
        assert processes
        attempt = asyncio.ensure_future(worker(b"hang", *bounds, NY))
        await settle()
        await time_.advance(EXPAND_TIMEOUT_S)
        with pytest.raises(CalendarFailed):
            await attempt
        for process in processes:
            process.join(5.0)  # returns as soon as the killed process is reaped
            assert not process.is_alive()
        assert [e.summary for e in await worker(BOTH_DAYS, *bounds, NY)] == ["Monday"]
    finally:
        worker.close()


def _hang_on_request(body, start, end, tz):
    """Runs in the worker process, so it must be importable there."""
    if body == b"hang":
        time.sleep(60)
    return expand(body, start, end, tz)
