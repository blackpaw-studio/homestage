"""The pure agenda model: parse HA's calendar.get_events response into one sorted, deduped day."""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from director.agenda.events import (
    BUSY, Event, day_bounds, from_attr, in_progress, merge, next_end, parse, to_attr, unended, upcoming_timed,
)

NY = ZoneInfo("America/New_York")
DAY = date(2026, 12, 21)


def at(hour: int, minute: int = 0, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=NY)


def timed(summary: str, start: str, end: str, **extra) -> dict:
    return {"summary": summary, "start": f"2026-12-21T{start}:00-05:00", "end": f"2026-12-21T{end}:00-05:00", **extra}


def all_day(summary: str, start: str = "2026-12-21", end: str = "2026-12-22") -> dict:
    return {"summary": summary, "start": start, "end": end}


def response(*per_calendar: list[dict]) -> dict:
    return {f"calendar.c{i}": {"events": events} for i, events in enumerate(per_calendar)}


def test_a_timed_event_is_read_in_the_zone_with_its_location():
    (event,) = parse(response([timed("Dentist", "15:00", "16:00", location="Main St")]), NY, DAY)
    assert event == Event("Dentist", at(15), at(16), False, "Main St")


def test_a_timed_event_in_another_offset_is_normalized_to_the_zone():
    raw = {"summary": "Call", "start": "2026-12-21T20:00:00+00:00", "end": "2026-12-21T21:00:00+00:00"}
    (event,) = parse(response([raw]), NY, DAY)
    assert (event.start, event.end) == (at(15), at(16))


def test_a_naive_timed_event_is_taken_as_zone_local():
    raw = {"summary": "Call", "start": "2026-12-21T15:00:00", "end": "2026-12-21T16:00:00"}
    (event,) = parse(response([raw]), NY, DAY)
    assert (event.start, event.end) == (at(15), at(16))


def test_an_all_day_event_spans_local_midnights_with_an_exclusive_end():
    (event,) = parse(response([all_day("Holiday")]), NY, DAY)
    assert event.all_day and event.start == at(0) and event.end == at(0, day=date(2026, 12, 22))


def test_a_multi_day_all_day_event_appears_on_each_day_it_covers():
    trip = all_day("Trip", "2026-12-20", "2026-12-23")
    for day in (date(2026, 12, 20), date(2026, 12, 21), date(2026, 12, 22)):
        assert [e.summary for e in parse(response([trip]), NY, day)] == ["Trip"]
    assert parse(response([trip]), NY, date(2026, 12, 23)) == ()
    assert parse(response([trip]), NY, date(2026, 12, 19)) == ()


def test_a_timed_event_running_since_yesterday_is_kept_and_one_ended_before_midnight_is_not():
    overnight = {"summary": "Flight", "start": "2026-12-20T22:00:00-05:00", "end": "2026-12-21T06:00:00-05:00"}
    over = {"summary": "Dinner", "start": "2026-12-20T18:00:00-05:00", "end": "2026-12-20T20:00:00-05:00"}
    assert [e.summary for e in parse(response([overnight, over]), NY, DAY)] == ["Flight"]


def test_an_empty_or_missing_summary_reads_as_busy():
    events = parse(response([timed("", "09:00", "10:00"), {"start": "2026-12-21T11:00:00-05:00",
                                                                     "end": "2026-12-21T12:00:00-05:00"},
                             timed("   ", "13:00", "14:00")]), NY, DAY)
    assert [e.summary for e in events] == [BUSY] * 3


def test_all_day_events_come_first_then_timed_by_start_across_calendars():
    events = parse(response([timed("Lunch", "12:00", "13:00"), all_day("Holiday")],
                            [timed("Standup", "09:00", "09:15"), all_day("Birthday")]), NY, DAY)
    assert [e.summary for e in events] == ["Birthday", "Holiday", "Standup", "Lunch"]


def test_the_same_summary_and_start_on_two_calendars_is_listed_once():
    both = timed("Team sync", "10:00", "11:00")
    events = parse(response([both], [dict(both, end="2026-12-21T10:30:00-05:00")]), NY, DAY)
    assert [e.summary for e in events] == ["Team sync"]
    assert len(parse(response([all_day("Holiday")], [all_day("Holiday")]), NY, DAY)) == 1


def test_the_same_summary_at_different_starts_is_kept():
    events = parse(response([timed("Gym", "07:00", "08:00"), timed("Gym", "18:00", "19:00")]), NY, DAY)
    assert len(events) == 2


def test_malformed_rows_and_calendars_are_skipped():
    raw = {"calendar.a": "boom", "calendar.b": {"events": "nope"}, "calendar.c": {"error": "x"},
           "calendar.d": {"events": [None, 7, {"summary": "No times"}, {"summary": "Bad", "start": "later",
                                                                         "end": "never"},
                                     timed("Fine", "09:00", "10:00")]}}
    assert [e.summary for e in parse(raw, NY, DAY)] == ["Fine"]
    assert parse(None, NY, DAY) == () and parse({}, NY, DAY) == ()


def test_merge_keeps_the_days_events_once_each_all_day_first():
    lunch = Event("Lunch", at(12), at(13), False)
    holiday = Event("Holiday", at(0), at(0, day=date(2026, 12, 22)), True)
    tomorrow = Event("Later", at(9, day=date(2026, 12, 22)), at(10, day=date(2026, 12, 22)), False)
    longer = Event("Lunch", at(12), at(14), False)  # the same event from a second calendar
    assert merge((longer, tomorrow, lunch, holiday), NY, DAY) == (holiday, lunch)


def test_day_bounds_are_local_midnights_even_on_a_dst_day():
    start, end = day_bounds(date(2026, 3, 8), NY)  # clocks spring forward: a 23-hour day
    assert (start.hour, end.hour, end.day) == (0, 0, 9)
    assert end.astimezone(timezone.utc) - start.astimezone(timezone.utc) == timedelta(hours=23)


def test_unended_counts_events_whose_end_is_still_ahead():
    events = parse(response([timed("Early", "08:00", "09:00"), timed("Late", "15:00", "16:00"), all_day("Holiday")]),
                   NY, DAY)
    assert [e.summary for e in unended(events, at(9))] == ["Holiday", "Late"]  # end == now has ended
    assert [e.summary for e in unended(events, at(8, 59))] == ["Holiday", "Early", "Late"]


def test_in_progress_is_a_timed_event_that_has_started_and_not_ended():
    events = parse(response([timed("Meeting", "10:00", "11:00"), all_day("Holiday")]), NY, DAY)
    assert in_progress(events, at(9, 59)) == ()
    assert [e.summary for e in in_progress(events, at(10))] == ["Meeting"]  # all-day is never "now"
    assert in_progress(events, at(11)) == ()


def test_upcoming_timed_are_the_timed_events_yet_to_start_in_order():
    events = parse(response([timed("B", "15:00", "16:00"), timed("A", "12:00", "13:00"), all_day("Holiday")]), NY, DAY)
    assert [e.summary for e in upcoming_timed(events, at(12))] == ["B"]  # A has started
    assert [e.summary for e in upcoming_timed(events, at(8))] == ["A", "B"]


def test_next_end_is_the_earliest_end_after_now():
    events = parse(response([timed("A", "09:00", "10:00"), timed("B", "09:30", "09:45")]), NY, DAY)
    assert next_end(events, at(9, 10)) == at(9, 45)
    assert next_end(events, at(10)) is None  # both have ended
    assert next_end((), at(9)) is None


def test_events_round_trip_through_the_entity_attribute():
    events = parse(response([timed("Dentist", "15:00", "16:00", location="Main St"), all_day("Holiday")]), NY, DAY)
    assert tuple(from_attr(to_attr(e), NY) for e in events) == events
