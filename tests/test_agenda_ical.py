"""iCalendar bytes to the events overlapping a window, in the home zone."""

from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from director.agenda.events import BUSY, Event, day_bounds
from director.agenda.ical import expand
from director.agenda.source import CalendarFailed

NY = ZoneInfo("America/New_York")
DAY = date(2026, 12, 21)  # a Monday
FIXTURES = Path(__file__).parent / "fixtures" / "ical"


def at(hour: int, minute: int = 0, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=NY)


def vevent(*lines: str, uid: str = "a") -> str:
    return "\n".join(["BEGIN:VEVENT", f"UID:{uid}", *lines, "END:VEVENT"])


def calendar(*parts: str) -> bytes:
    return "\r\n".join("\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", *parts, "END:VCALENDAR"]).split("\n")).encode()


def on(body: bytes, day: date = DAY) -> tuple[Event, ...]:
    return expand(body, *day_bounds(day, NY), NY)


def times(events: tuple[Event, ...]) -> list[tuple[str, datetime, datetime]]:
    return [(e.summary, e.start, e.end) for e in events]


def timed(start: str, end: str, *extra: str, summary: str = "Thing", uid: str = "a") -> str:
    return vevent(f"DTSTART;TZID=America/New_York:{start}", f"DTEND;TZID=America/New_York:{end}",
                  f"SUMMARY:{summary}", *extra, uid=uid)


def weekly(*extra: str) -> str:
    return timed("20261207T090000", "20261207T100000", "RRULE:FREQ=WEEKLY", *extra, summary="Weekly")


def test_a_moved_occurrence_replaces_the_original():
    moved = timed("20261221T140000", "20261221T150000",
                  "RECURRENCE-ID;TZID=America/New_York:20261221T090000", summary="Moved")
    assert times(on(calendar(weekly(), moved))) == [("Moved", at(14), at(15))]


def test_an_occurrence_moved_to_another_day_shows_only_there():
    moved = timed("20261223T140000", "20261223T150000",
                  "RECURRENCE-ID;TZID=America/New_York:20261221T090000", summary="Moved")
    body = calendar(weekly(), moved)
    assert on(body) == ()
    assert [e.summary for e in on(body, date(2026, 12, 23))] == ["Moved"]


def test_a_cancelled_override_removes_only_that_occurrence():
    cancelled = timed("20261221T090000", "20261221T100000",
                      "RECURRENCE-ID;TZID=America/New_York:20261221T090000", "STATUS:CANCELLED")
    body = calendar(weekly(), cancelled)
    assert on(body) == ()
    assert len(on(body, date(2026, 12, 28))) == 1


def test_a_cancelled_event_is_dropped():
    assert on(calendar(timed("20261221T090000", "20261221T100000", "STATUS:CANCELLED"))) == ()


def test_an_excluded_date_is_skipped():
    body = calendar(weekly("EXDATE;TZID=America/New_York:20261221T090000"))
    assert on(body) == ()
    assert len(on(body, date(2026, 12, 14))) == 1


def test_an_added_date_is_included():
    body = calendar(timed("20261201T090000", "20261201T100000", "RDATE;TZID=America/New_York:20261221T090000"))
    assert times(on(body)) == [("Thing", at(9), at(10))]


def test_a_custom_time_zone_definition_is_honoured():
    zone = "\n".join(["BEGIN:VTIMEZONE", "TZID:Office Time", "BEGIN:STANDARD", "DTSTART:19700101T000000",
                      "TZOFFSETFROM:+0300", "TZOFFSETTO:+0300", "END:STANDARD", "END:VTIMEZONE"])
    event = vevent("DTSTART;TZID=Office Time:20261221T180000", "DTEND;TZID=Office Time:20261221T190000",
                   "SUMMARY:Call")
    assert times(on(calendar(zone, event))) == [("Call", at(10), at(11))]


def test_a_series_keeps_its_wall_time_across_a_dst_change():
    body = calendar(timed("20261025T090000", "20261025T100000", "RRULE:FREQ=WEEKLY"))
    day = date(2026, 11, 1)  # clocks fall back
    (event,) = on(body, day)
    assert (event.start, event.start.utcoffset()) == (at(9, day=day), timedelta(hours=-5))


def test_floating_times_are_in_the_home_zone():
    body = calendar(vevent("DTSTART:20261221T090000", "DTEND:20261221T100000", "RRULE:FREQ=DAILY"))
    assert times(on(body)) == [(BUSY, at(9), at(10))]


def test_an_all_day_end_is_exclusive():
    body = calendar(vevent("DTSTART;VALUE=DATE:20261219", "DTEND;VALUE=DATE:20261221", "SUMMARY:Trip"))
    assert on(body) == ()
    assert on(body, date(2026, 12, 20)) == (
        Event("Trip", at(0, day=date(2026, 12, 19)), at(0), True),)


@pytest.mark.parametrize("extra", [(), ("DTEND;VALUE=DATE:20261221",)])
def test_an_all_day_event_without_a_later_end_lasts_one_day(extra):
    body = calendar(vevent("DTSTART;VALUE=DATE:20261221", *extra, "SUMMARY:Bins"))
    assert times(on(body)) == [("Bins", at(0), at(0, day=date(2026, 12, 22)))]


def test_a_duration_gives_the_end():
    body = calendar(vevent("DTSTART:20261221T150000Z", "DURATION:PT90M"))
    assert times(on(body)) == [(BUSY, at(10), at(11, 30))]


def test_an_event_spanning_the_window_from_before_is_included():
    body = calendar(timed("20261220T230000", "20261221T010000"))
    assert len(on(body)) == 1


@pytest.mark.parametrize("rule", [
    "FREQ=SECONDLY",
    "FREQ=MINUTELY",
    "FREQ=DAILY;INTERVAL=0",  # never advances
    f"FREQ=DAILY;BYMINUTE={','.join(map(str, range(60)))};BYSECOND=0,30",
])
def test_a_rule_that_would_take_forever_to_expand_is_skipped(rule):
    body = calendar(timed("20000101T000000", "20000101T000100", f"RRULE:{rule}", uid="flood"),
                    timed("20261221T090000", "20261221T100000", summary="Kept", uid="b"))
    assert [e.summary for e in on(body)] == ["Kept"]


@pytest.mark.parametrize("bad", [
    vevent("DTSTART:not-a-time", "SUMMARY:Bad", uid="bad"),
    vevent("SUMMARY:No start", uid="bad"),
    vevent("DTSTART:20261221T090000Z", "RRULE:FREQ=SOMETIMES", uid="bad"),
    vevent("DTSTART:20261221T090000Z", "DURATION:soon", uid="bad"),
    vevent("this line is garbage", uid="bad"),
])
def test_one_bad_event_never_drops_the_rest(bad):
    body = calendar(bad, timed("20261221T150000", "20261221T160000", summary="Kept", uid="b"))
    assert "Kept" in [e.summary for e in on(body)]


def test_a_bad_override_leaves_the_series_in_place():
    bad = vevent("DTSTART:nonsense", "RECURRENCE-ID;TZID=America/New_York:20261221T090000")
    assert [e.summary for e in on(calendar(weekly(), bad))] == ["Weekly"]


def test_events_without_a_uid_are_separate():
    body = calendar(*(f"BEGIN:VEVENT\nDTSTART:20261221T1{h}0000Z\nDURATION:PT1H\nSUMMARY:{h}\nEND:VEVENT" for h in (4, 5)))
    assert [e.summary for e in on(body)] == ["4", "5"]


@pytest.mark.parametrize("body", [
    b"<!DOCTYPE html><html><body>Sign in: to continue</body></html>",
    b"",
    b"BEGIN:VEVENT\r\nUID:a\r\nEND:VEVENT\r\n",
    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n",
    b"\x89PNG\r\n\x1a\n\x00\x00",
])
def test_a_body_that_is_not_a_calendar_fails_without_quoting_it(body):
    with pytest.raises(CalendarFailed) as raised:
        on(body)
    assert raised.value.reason == "not a calendar"
    assert raised.value.__cause__ is None and raised.value.__suppress_context__


def test_an_empty_calendar_has_no_events():
    assert on(calendar()) == ()


def test_a_google_export():
    assert times(on((FIXTURES / "google.ics").read_bytes())) == [
        ("Recycling", at(0), at(0, day=date(2026, 12, 22))),
        ("Standup", at(9), at(9, 30)),
        ("Dentist", at(15), at(16)),
    ]


def test_an_icloud_export():
    events = on((FIXTURES / "icloud.ics").read_bytes())
    assert times(events) == [
        ("Change the filter", at(0), at(0, day=date(2026, 12, 22))),
        ("Piano lesson (moved)", at(19), at(20)),
    ]


@pytest.mark.parametrize("end", [["DTEND;TZID=America/New_York:20261221T090000"],
                                 ["DURATION:PT0S"], []])
def test_a_timed_event_that_lasts_no_time_is_left_out_as_home_assistant_events_are(end):
    body = calendar(vevent("DTSTART;TZID=America/New_York:20261221T090000", *end, "SUMMARY:Instant"),
                    timed("20261221T100000", "20261221T110000", uid="b"))
    assert [e.summary for e in on(body)] == ["Thing"]
