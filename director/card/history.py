"""Recorded-history lookups for card replay: state at an instant, change instants, and a
bounded, single-flight cache over `HaHistory` so scrubbing doesn't refetch.

Two kinds of entries, both keyed by the sorted entity set (so editing a card gets fresh keys):
trigger states (states only, 60 s TTL) and render buckets (one UTC hour with attributes; 1 h TTL once
the hour ended over 5 minutes ago, 30 s while it is recent or overlaps the present). At most 4 HA queries
run at once; beyond 32 waiting, HistoryBusy.
"""

from __future__ import annotations

import asyncio
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from director.clock import Clock
from director.ha import HISTORY_TIMEOUT_S, HaHistory, HistoryRecord

CHANGES_LIMIT = 500
BUCKET = timedelta(hours=1)
SETTLE_S = 300.0  # the recorder may lag; an hour that ended longer ago than this is final
FINAL_BUCKET_TTL_S = 3600.0  # even a final hour is refetched eventually, in case it was incomplete
STATE_TTL_S = 60.0
LIVE_BUCKET_TTL_S = 30.0
BUCKET_LIMIT = 48
STATE_LIMIT = 8
# Separate record budgets, so a chatty trigger sensor can't flush the render buckets (or the reverse),
# and no single result is cached if it would take more than half of its budget.
BUCKET_RECORD_LIMIT = 200_000
STATE_RECORD_LIMIT = 400_000
BUCKET_TIMEOUT_S = HISTORY_TIMEOUT_S
MOMENTS_TIMEOUT_S = 45.0  # a 30-day states query reads far more than one hour

MAX_CONCURRENT_FETCHES = 4
MAX_WAITING_FETCHES = 32  # queued behind the running ones; one full 24 h /changes range fits


class HistoryBusy(Exception):
    """Too many history queries are running or queued; Home Assistant is protected, try again."""


Records = Mapping[str, tuple[HistoryRecord, ...]]


def state_at(records: Sequence[HistoryRecord], t: datetime) -> HistoryRecord | None:
    """The last record at or before `t` (records ordered by time), or None before the first."""
    index = bisect_right([r.at for r in records], t)
    return records[index - 1] if index else None


def changes(records: Mapping[str, Sequence[HistoryRecord]], start: datetime, end: datetime,
            limit: int = CHANGES_LIMIT) -> tuple[datetime, ...]:
    """Sorted, distinct instants in [start, end] at which any entity's state or attributes changed.

    A record repeating the previous state and attributes (an hour-bucket carry-over) isn't a change.
    """
    instants: set[datetime] = set()
    for series in records.values():
        previous: HistoryRecord | None = None
        for record in series:
            novel = previous is None or (record.state, record.attributes) != (previous.state, previous.attributes)
            if novel and start <= record.at <= end:
                instants.add(record.at)
            previous = record
    return tuple(sorted(instants)[:limit])


def hour_start(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)


@dataclass(frozen=True)
class _Entry:
    records: Records
    expires: float  # monotonic seconds
    size: int


class HistoryCache:
    def __init__(self, ha: HaHistory, clock: Clock, *, bucket_limit: int = BUCKET_LIMIT,
                 state_limit: int = STATE_LIMIT, bucket_record_limit: int = BUCKET_RECORD_LIMIT,
                 state_record_limit: int = STATE_RECORD_LIMIT,
                 max_concurrent: int = MAX_CONCURRENT_FETCHES, max_waiting: int = MAX_WAITING_FETCHES) -> None:
        self._ha = ha
        self._slots = asyncio.Semaphore(max_concurrent)
        self._max_waiting = max_waiting
        self._waiting = 0
        self._clock = clock
        self._limits = {"bucket": bucket_limit, "state": state_limit}
        self._record_limits = {"bucket": bucket_record_limit, "state": state_record_limit}
        self._entries: dict[str, OrderedDict[tuple, _Entry]] = {"bucket": OrderedDict(), "state": OrderedDict()}
        self._inflight: dict[tuple, asyncio.Task] = {}

    async def trigger_states(self, entity_ids: Sequence[str], start: datetime, end: datetime) -> Records:
        """States only (no attributes) over [start, end], for deriving moments; cached for a minute."""
        ids = _key(entity_ids)
        key = ("state", ids, start.astimezone(timezone.utc).date())

        def fetch():
            return self._ha.history(ids, start, end, attributes=False, timeout=MOMENTS_TIMEOUT_S)

        return await self._get("state", key, fetch, lambda: self._clock.monotonic() + STATE_TTL_S)

    async def records(self, entity_ids: Sequence[str], start: datetime, end: datetime) -> Records:
        """States with attributes over the UTC hours covering [start, end], oldest first, each
        entity's first record being its state at the first hour's start."""
        ids = _key(entity_ids)
        first, last = hour_start(start), hour_start(end)
        hours = [first + BUCKET * n for n in range(int((last - first) / BUCKET) + 1)]
        buckets = await asyncio.gather(*(self._bucket(ids, h) for h in hours))
        return {e: _merge(b.get(e, ()) for b in buckets) for e in ids}

    async def _bucket(self, ids: tuple[str, ...], hour: datetime) -> Records:
        end = hour + BUCKET

        def fetch():
            return self._ha.history(ids, hour, end, attributes=True, timeout=BUCKET_TIMEOUT_S)

        def expires() -> float:
            final = end <= self._clock.now() - timedelta(seconds=SETTLE_S)
            return self._clock.monotonic() + (FINAL_BUCKET_TTL_S if final else LIVE_BUCKET_TTL_S)

        return await self._get("bucket", ("bucket", ids, hour), fetch, expires)

    async def _get(self, kind: str, key: tuple, fetch, expires) -> Records:
        entries = self._entries[kind]
        entry = entries.get(key)
        if entry is not None and self._clock.monotonic() < entry.expires:
            entries.move_to_end(key)
            return entry.records
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.ensure_future(self._fill(kind, key, fetch, expires))
            self._inflight[key] = task
            task.add_done_callback(lambda t: (self._inflight.pop(key, None), t.cancelled() or t.exception()))
        # Shielded: one caller giving up (an aborted request) must not cancel the fetch others wait on.
        return await asyncio.shield(task)

    async def _fill(self, kind: str, key: tuple, fetch, expires) -> Records:
        records = await self._limited(fetch)
        size = sum(len(r) for r in records.values())
        if size * 2 <= self._record_limits[kind]:
            self._entries[kind][key] = _Entry(records, expires(), size)
            self._entries[kind].move_to_end(key)
            self._evict(kind)
        return records

    async def _limited(self, fetch):
        """Run `fetch` when one of the global slots is free; refuse when too many are already queued."""
        if self._slots.locked() and self._waiting >= self._max_waiting:
            raise HistoryBusy("too many history queries in flight")
        self._waiting += 1
        try:
            await self._slots.acquire()
        finally:
            self._waiting -= 1
        try:
            return await fetch()
        finally:
            self._slots.release()

    def _evict(self, kind: str) -> None:
        entries = self._entries[kind]
        while entries and (len(entries) > self._limits[kind]
                           or sum(e.size for e in entries.values()) > self._record_limits[kind]):
            entries.popitem(last=False)


def _key(entity_ids: Sequence[str]) -> tuple[str, ...]:
    return tuple(sorted(set(entity_ids)))


def _merge(series: Iterable[Sequence[HistoryRecord]]) -> tuple[HistoryRecord, ...]:
    seen: dict[tuple, HistoryRecord] = {}
    for records in series:
        for r in records:
            seen.setdefault((r.at, r.state), r)
    return tuple(sorted(seen.values(), key=lambda r: r.at))
