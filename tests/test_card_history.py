"""state_at / changes lookups and the bounded, single-flight history cache."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from director.card.history import HistoryBusy, HistoryCache, changes, state_at
from director.ha import HaUnavailable, HistoryRecord
from tests.fakes import FakeClock, settle

T0 = datetime(2026, 12, 5, 20, 30, tzinfo=timezone.utc)
A, B = "sensor.a", "sensor.b"


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def rec(minutes: float, state: str = "x", **attrs) -> HistoryRecord:
    return HistoryRecord(at(minutes), state, attrs)


def test_state_at_is_the_last_record_at_or_before_t():
    records = [rec(0, "a"), rec(10, "b"), rec(30, "c")]
    assert state_at(records, at(10)).state == "b"  # exact
    assert state_at(records, at(20)).state == "b"  # a gap
    assert state_at(records, at(99)).state == "c"


def test_state_at_before_the_first_record_is_none():
    assert state_at([rec(5)], at(4)) is None
    assert state_at([], at(4)) is None


def test_changes_are_sorted_deduped_and_cover_every_entity():
    got = changes({A: [rec(0, "a"), rec(20, "b")], B: [rec(10, "a"), rec(20, "z")]}, at(-1), at(60))
    assert got == (at(0), at(10), at(20))


def test_changes_skip_records_that_repeat_the_previous_state_and_attributes():
    records = [rec(0, "a", n=1), rec(10, "a", n=1), rec(20, "a", n=2)]
    assert changes({A: records}, at(-1), at(60)) == (at(0), at(20))


def test_changes_stay_inside_the_range_and_are_capped():
    records = [rec(m, str(m)) for m in range(100)]
    assert changes({A: records}, at(10), at(19)) == tuple(at(m) for m in range(10, 20))
    assert len(changes({A: records}, at(-1), at(200), limit=7)) == 7


class FakeHistory:
    """An HaHistory serving fixed records, counting calls, optionally held open or failing."""

    def __init__(self, records=None) -> None:
        self.records = records or {A: (rec(-600, "a"), rec(5, "b")), B: ()}
        self.calls: list[tuple] = []
        self.timeouts: list[float | None] = []
        self.gate: asyncio.Event | None = None
        self.fail = False
        self.running = 0
        self.peak = 0

    async def history(self, entity_ids, start, end, *, attributes, timeout=None):
        self.calls.append((tuple(entity_ids), start, end, attributes))
        self.timeouts.append(timeout)
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            if self.gate is not None:
                await self.gate.wait()
        finally:
            self.running -= 1
        if self.fail:
            raise HaUnavailable("down")
        return {e: tuple(r for r in self.records.get(e, ()) if r.at < end) for e in entity_ids}


@pytest.fixture
def clock():
    return FakeClock(T0 + timedelta(days=3))


@pytest.fixture
def ha():
    return FakeHistory()


async def test_records_cover_the_hour_buckets_of_the_range(ha, clock):
    cache = HistoryCache(ha, clock)
    got = await cache.records([A, B], at(-2), at(5))
    assert [r.state for r in got[A]] == ["a", "b"] and got[B] == ()
    assert all(call[3] is True for call in ha.calls)  # attributes come with render buckets


async def test_a_second_scrub_in_the_same_hour_does_not_refetch(ha, clock):
    cache = HistoryCache(ha, clock)
    await cache.records([A], at(1), at(1))
    await cache.records([A], at(2), at(2))
    assert len(ha.calls) == 1


async def test_entity_order_does_not_change_the_key(ha, clock):
    cache = HistoryCache(ha, clock)
    await cache.records([A, B], at(1), at(1))
    await cache.records([B, A], at(1), at(1))
    assert len(ha.calls) == 1


async def test_a_changed_entity_set_fetches_again(ha, clock):
    cache = HistoryCache(ha, clock)
    await cache.records([A], at(1), at(1))
    await cache.records([A, B], at(1), at(1))
    assert len(ha.calls) == 2


async def test_a_bucket_overlapping_the_present_refetches_after_30s(ha):
    now = FakeClock(T0)
    cache = HistoryCache(ha, now)
    await cache.records([A], at(-1), at(-1))
    await now.advance(29)
    await cache.records([A], at(-1), at(-1))
    assert len(ha.calls) == 1
    await now.advance(2)
    await cache.records([A], at(-1), at(-1))
    assert len(ha.calls) == 2


async def test_a_finished_bucket_is_cached_for_an_hour_not_forever(ha, clock):
    cache = HistoryCache(ha, clock)
    await cache.records([A], at(1), at(1))
    await clock.advance(30 * 60)
    await cache.records([A], at(1), at(1))
    assert len(ha.calls) == 1
    await clock.advance(31 * 60)
    await cache.records([A], at(1), at(1))
    assert len(ha.calls) == 2


async def test_an_hour_that_ended_under_five_minutes_ago_may_still_be_filling_in(ha):
    now = FakeClock(T0 + timedelta(minutes=32))  # 21:02; the 20:00 hour ended at 21:00
    cache = HistoryCache(ha, now)
    await cache.records([A], at(1), at(1))
    await now.advance(31)
    await cache.records([A], at(1), at(1))
    assert len(ha.calls) == 2  # the 30 s live TTL, not the hour


async def test_concurrent_requests_share_one_fetch(ha, clock):
    ha.gate = asyncio.Event()
    cache = HistoryCache(ha, clock)
    first = asyncio.create_task(cache.records([A], at(1), at(1)))
    second = asyncio.create_task(cache.records([A], at(2), at(2)))
    await settle()
    ha.gate.set()
    await asyncio.gather(first, second)
    assert len(ha.calls) == 1


async def test_a_cancelled_caller_does_not_cancel_the_shared_fetch(ha, clock):
    ha.gate = asyncio.Event()
    cache = HistoryCache(ha, clock)
    first = asyncio.create_task(cache.records([A], at(1), at(1)))
    second = asyncio.create_task(cache.records([A], at(1), at(1)))
    await settle()
    first.cancel()
    await settle()
    ha.gate.set()
    assert [r.state for r in (await second)[A]] == ["a", "b"]


async def test_a_failed_fetch_is_not_cached(ha, clock):
    cache = HistoryCache(ha, clock)
    ha.fail = True
    with pytest.raises(HaUnavailable):
        await cache.records([A], at(1), at(1))
    ha.fail = False
    assert (await cache.records([A], at(1), at(1)))[A]
    assert len(ha.calls) == 2


async def test_bucket_entries_are_evicted_least_recently_used_first(ha, clock):
    cache = HistoryCache(ha, clock, bucket_limit=2)
    hour = [at(60 * h) for h in range(3)]
    await cache.records([A], hour[0], hour[0])
    await cache.records([A], hour[1], hour[1])
    await cache.records([A], hour[0], hour[0])  # touch the first
    await cache.records([A], hour[2], hour[2])  # evicts the second
    ha.calls.clear()
    await cache.records([A], hour[0], hour[0])
    assert ha.calls == []
    await cache.records([A], hour[1], hour[1])
    assert len(ha.calls) == 1


async def test_the_bucket_record_budget_evicts_the_oldest_buckets(clock):
    many = tuple(rec(-600 + i, str(i)) for i in range(10))
    ha = FakeHistory({A: many})
    cache = HistoryCache(ha, clock, bucket_record_limit=25)
    for minute in (1, 61, 121):
        await cache.records([A], at(minute), at(minute))
    ha.calls.clear()
    await cache.records([A], at(121), at(121))
    assert ha.calls == []
    await cache.records([A], at(1), at(1))
    assert len(ha.calls) == 1


async def test_a_result_bigger_than_half_its_budget_is_served_but_not_cached(clock):
    many = tuple(rec(-600 + i, str(i)) for i in range(10))
    ha = FakeHistory({A: many})
    cache = HistoryCache(ha, clock, bucket_record_limit=19)
    await cache.records([A], at(1), at(1))
    await cache.records([A], at(1), at(1))
    assert len(ha.calls) == 2


async def test_a_chatty_trigger_never_evicts_render_buckets_nor_the_reverse(clock):
    ha = FakeHistory({A: tuple(rec(-600 + i, str(i)) for i in range(10)),
                      B: tuple(rec(-600 + i, str(i)) for i in range(100))})
    cache = HistoryCache(ha, clock, bucket_record_limit=40, state_record_limit=300)
    await cache.records([A], at(1), at(1))  # a 10-record bucket
    start, end = clock.now() - timedelta(days=30), clock.now()
    await cache.trigger_states([B], start, end)  # 100 records: within half of its own budget
    await cache.trigger_states([A], start, end)
    await cache.trigger_states([B], start, end)
    await cache.records([A], at(1), at(1))
    assert [c[3] for c in ha.calls].count(True) == 1  # the bucket was never evicted
    assert [c[3] for c in ha.calls].count(False) == 2  # both state entries stayed cached


async def test_the_thirty_day_moments_query_gets_a_longer_timeout_than_an_hour_bucket(ha, clock):
    cache = HistoryCache(ha, clock)
    await cache.records([A], at(1), at(1))
    await cache.trigger_states([A], clock.now() - timedelta(days=30), clock.now())
    assert ha.timeouts == [15.0, 45.0]


async def test_trigger_states_ask_for_states_only_and_cache_for_a_minute(ha, clock):
    cache = HistoryCache(ha, clock)
    start, end = clock.now() - timedelta(days=30), clock.now()
    await cache.trigger_states([A], start, end)
    await cache.trigger_states([A], start, end)
    assert len(ha.calls) == 1 and ha.calls[0][3] is False
    await clock.advance(61)
    await cache.trigger_states([A], start, clock.now())
    assert len(ha.calls) == 2


async def test_history_queries_never_exceed_the_concurrency_limit_and_excess_is_refused(ha, clock):
    ha.gate = asyncio.Event()
    cache = HistoryCache(ha, clock, max_concurrent=2, max_waiting=3)
    requests = [asyncio.create_task(cache.records([A], at(60 * h), at(60 * h))) for h in range(10)]
    await settle()
    assert ha.running == 2
    ha.gate.set()
    results = await asyncio.gather(*requests, return_exceptions=True)
    assert ha.peak == 2
    assert sum(isinstance(r, HistoryBusy) for r in results) == 5
    assert sum(isinstance(r, dict) for r in results) == 5


async def test_a_refused_request_is_not_cached_and_succeeds_once_there_is_room(ha, clock):
    ha.gate = asyncio.Event()
    cache = HistoryCache(ha, clock, max_concurrent=1, max_waiting=0)
    first = asyncio.create_task(cache.records([A], at(0), at(0)))
    await settle()
    with pytest.raises(HistoryBusy):
        await cache.records([A], at(120), at(120))
    ha.gate.set()
    await first
    assert (await cache.records([A], at(120), at(120)))[A]
