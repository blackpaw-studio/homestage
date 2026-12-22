"""One Home Assistant calendar as a ``CalendarSource``."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Mapping
from datetime import datetime, tzinfo

from director.agenda.events import Event, read
from director.agenda.poller import POLL_S, STALE_S, CalendarState, Fetch
from director.agenda.source import CalendarFailed
from director.ha import HaUnavailable


class HaCalendar:
    """A calendar entity read through ``calendar.get_events``. Failure reasons are Home Assistant's own wording."""

    poll_s = POLL_S
    stale_s = STALE_S
    native = False

    def __init__(self, entity_id: str, fetch: Fetch, calendar_state: CalendarState,
                 listed: Callable[[], tuple[str, ...]] = lambda: ()) -> None:
        self.id = entity_id
        self._fetch = fetch
        self._calendar_state = calendar_state
        self._listed = listed  # the HA calendars in settings

    def problem(self) -> str | None:
        """Why this calendar is broken right now, known without asking for its events."""
        return "not found" if self._calendar_state(self.id) is None else None

    async def fetch(self, start: datetime, end: datetime, tz: tzinfo) -> tuple[Event, ...]:
        if self._calendar_state(self.id) is None:  # HA hasn't told us about it (yet): don't ask
            # With another listed calendar known, this one is really gone; with none, HA may just be reconnecting.
            raise CalendarFailed("not found",
                                 drop=any(self._calendar_state(c) is not None for c in self._listed()))
        # HA leaves an unavailable entity out of the call and then refuses it, so look before asking, and again
        # afterwards in case it became unavailable while the call was in flight.
        self._check_available()
        try:
            response = await self._fetch((self.id,), start, end)
        except HaUnavailable as exc:
            self._check_available()
            raise CalendarFailed(str(exc)) from None
        self._check_available()
        if not isinstance(response, Mapping) or self.id not in response:
            raise CalendarFailed("no events returned", drop=True)
        return tuple(e for e in read({self.id: response[self.id]}, tz) if e.start < end and e.end > start)

    def _check_available(self) -> None:
        state = self._calendar_state(self.id)
        if state is not None and state.state == "unavailable":
            raise CalendarFailed("unavailable", drop=True)

    def signature(self) -> Hashable:
        data = self._calendar_state(self.id)
        if data is None:
            return None
        return (data.state, tuple(sorted((str(k), str(v)) for k, v in data.attributes.items())))
