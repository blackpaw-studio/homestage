"""The calendar fetch the poller uses: HA's read-only `calendar.get_events` over one window."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from director.agenda.poller import Fetch
from director.ha import HaServices


def calendar_fetch(ha: HaServices) -> Fetch:
    async def fetch(calendars: Sequence[str], start: datetime, end: datetime) -> object:
        return await ha.call_service("calendar", "get_events",
                                     {"start_date_time": start.isoformat(), "end_date_time": end.isoformat()},
                                     {"entity_id": list(calendars)})

    return fetch
