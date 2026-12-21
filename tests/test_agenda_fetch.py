"""The calendar fetch: HA's get_events over the local day, for the calendars asked for."""

from datetime import datetime
from zoneinfo import ZoneInfo

from director.agenda.fetch import calendar_fetch

NY = ZoneInfo("America/New_York")


async def test_it_asks_ha_for_the_events_of_the_window_on_the_listed_calendars():
    sent = []

    class Ha:
        async def call_service(self, domain, service, data=None, target=None, *, timeout=None):
            sent.append((domain, service, data, target))
            return {"calendar.family": {"events": []}}

    got = await calendar_fetch(Ha())(("calendar.family", "calendar.work"), datetime(2026, 12, 21, tzinfo=NY),
                                     datetime(2026, 12, 22, tzinfo=NY))
    assert got == {"calendar.family": {"events": []}}
    assert sent == [("calendar", "get_events",
                     {"start_date_time": "2026-12-21T00:00:00-05:00", "end_date_time": "2026-12-22T00:00:00-05:00"},
                     {"entity_id": ["calendar.family", "calendar.work"]})]
