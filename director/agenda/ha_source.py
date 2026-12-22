"""One Home Assistant calendar as a ``CalendarSource``."""

from __future__ import annotations

from collections.abc import Hashable, Mapping
from datetime import datetime, tzinfo

from director.agenda.events import Event, read
from director.agenda.poller import POLL_S, STALE_S, CalendarState, Fetch
from director.agenda.source import CalendarFailed
from director.ha import HaUnavailable


class HaCalendar:
    """A calendar entity read through ``calendar.get_events``. Failure reasons are Home Assistant's own wording."""

    poll_s = POLL_S
    stale_s = STALE_S

    def __init__(self, entity_id: str, fetch: Fetch, calendar_state: CalendarState) -> None:
        self.id = entity_id
        self._fetch = fetch
        self._calendar_state = calendar_state

    async def fetch(self, start: datetime, end: datetime, tz: tzinfo) -> tuple[Event, ...]:
        if self._calendar_state(self.id) is None:  # HA hasn't told us about it (yet): don't ask
            raise CalendarFailed("not found")
        try:
            response = await self._fetch((self.id,), start, end)
        except HaUnavailable as exc:
            raise CalendarFailed(str(exc)) from None
        state = self._calendar_state(self.id)
        if state is not None and state.state == "unavailable":
            raise CalendarFailed("unavailable")
        if not isinstance(response, Mapping) or self.id not in response:
            raise CalendarFailed("no events returned")
        return tuple(e for e in read({self.id: response[self.id]}, tz) if e.start < end and e.end > start)

    def signature(self) -> Hashable:
        data = self._calendar_state(self.id)
        if data is None:
            return None
        return (data.state, tuple(sorted((str(k), str(v)) for k, v in data.attributes.items())))
