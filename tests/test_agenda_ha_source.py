"""A Home Assistant calendar as a CalendarSource: one entity, today's reasons, refetch on a state change."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from director.agenda.events import Event
from director.agenda.ha_source import HaCalendar
from director.agenda.source import CalendarFailed
from director.ha import EntityData, HaUnavailable

NY = ZoneInfo("America/New_York")
CAL = "calendar.family"
START = datetime(2026, 12, 21, tzinfo=NY)
END = datetime(2026, 12, 22, tzinfo=NY)
OFF = EntityData("off", {})


def row(summary: str, start: str, end: str) -> dict:
    return {"summary": summary, "start": start, "end": end}


class Ha:
    """The fetch and the entity state HaCalendar is given."""

    def __init__(self, reply: object = None, state: EntityData | None = OFF) -> None:
        self.reply = reply
        self.current = state
        self.asked: list[tuple] = []

    async def fetch(self, calendars, start, end) -> object:
        self.asked.append((tuple(calendars), start, end))
        if self.current is not None and self.current.state == "unavailable":  # HA leaves it out, then refuses
            raise HaUnavailable("Service call did not match any entities")
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def source(self) -> HaCalendar:
        return HaCalendar(CAL, self.fetch, lambda entity_id: self.current if entity_id == CAL else None)


async def failure(ha: Ha) -> str:
    with pytest.raises(CalendarFailed) as raised:
        await ha.source().fetch(START, END, NY)
    return raised.value.reason


async def test_it_reads_its_own_calendars_events_for_the_window():
    ha = Ha({CAL: {"events": [row("Dentist", "2026-12-21T20:00:00+00:00", "2026-12-21T21:00:00+00:00"),
                              row("Tomorrow", "2026-12-22", "2026-12-23")]},
             "calendar.other": {"events": [row("Not mine", "2026-12-21", "2026-12-22")]}})
    assert await ha.source().fetch(START, END, NY) == (
        Event("Dentist", datetime(2026, 12, 21, 15, tzinfo=NY), datetime(2026, 12, 21, 16, tzinfo=NY), False),)
    assert ha.asked == [((CAL,), START, END)]


async def test_a_calendar_home_assistant_does_not_know_is_not_asked_for():
    ha = Ha({CAL: {"events": []}}, state=None)
    assert await failure(ha) == "not found"
    assert ha.asked == []


async def test_a_refused_call_keeps_home_assistants_reason():
    assert await failure(Ha(HaUnavailable("Home Assistant disconnected"))) == "Home Assistant disconnected"


async def test_an_unavailable_calendar_loses_its_events_without_being_asked_for():
    ha = Ha({CAL: {"events": []}}, state=EntityData("unavailable", {}))
    with pytest.raises(CalendarFailed) as raised:
        await ha.source().fetch(START, END, NY)
    assert (raised.value.reason, raised.value.drop) == ("unavailable", True)
    assert ha.asked == []


@pytest.mark.parametrize("refused", [True, False])
async def test_a_calendar_turning_unavailable_during_the_call_loses_its_events(refused):
    ha = Ha({CAL: {"events": []}})

    async def fetch(calendars, start, end):
        ha.current = EntityData("unavailable", {})
        if refused:
            raise HaUnavailable("Service call did not match any entities")
        return ha.reply

    ha.fetch = fetch
    with pytest.raises(CalendarFailed) as raised:
        await ha.source().fetch(START, END, NY)
    assert (raised.value.reason, raised.value.drop) == ("unavailable", True)


@pytest.mark.parametrize("reply", [{}, None, {"calendar.other": {"events": []}}])
async def test_a_reply_without_the_calendar_is_a_failure(reply):
    assert await failure(Ha(reply)) == "no events returned"


def test_the_signature_changes_with_the_entitys_state_or_attributes_only():
    ha = Ha(state=EntityData("off", {"message": "Lunch"}))
    source = ha.source()
    seen = source.signature()
    ha.current = EntityData("off", {"message": "Lunch"})
    assert source.signature() == seen
    for changed in (EntityData("on", {"message": "Lunch"}), EntityData("off", {"message": "Gym"}), None):
        ha.current = changed
        assert source.signature() != seen
    assert hash(seen) is not None
