"""The calendar activity ("next up" chip): when it shows (the probe and its pure helpers), how it draws, and when the
header has to look again."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import MappingProxyType

import pytest
from pydantic import ValidationError

from director.activities.calendar import NextUp, countdown_step, next_change_in, next_up
from director.activities.logos import NO_LOGOS
from director.activities.model import AGENDA_TODAY, Activity, ActivityPatch
from director.activities.select import Inactive, Selected, select
from director.agenda.events import Event, to_attr
from director.card.header.island import Geometry
from director.card.header.pair import pick_tier
from director.card.header.tokens import FRAME
from director.card.header.shapes import T
from director.card.header.templates import RENDERERS, TEMPLATES
from director.card.header.templates import calendar as cal_template
from director.card.layout import GOLD
from director.ha import EntityData
from tests.island_padding import content_insets
from tests.test_header_island import TZ, Ha as IslandHa, header

DAY = datetime(2026, 12, 21, tzinfo=TZ)


def at(hour: int, minute: int = 0, second: int = 0) -> datetime:
    return DAY.replace(hour=hour, minute=minute, second=second)


def timed(title: str, start: datetime, mins: int = 45) -> Event:
    return Event(title, start, start + timedelta(minutes=mins), False)


def agenda(*events: Event) -> EntityData:
    return EntityData(str(len(events)), MappingProxyType({"events": [to_attr(e) for e in events]}))


def activity(lead_min: int = 30, **extra) -> Activity:
    return Activity(id="next-up", name="Next up", enabled=True, entity=AGENDA_TODAY,
                    template={"type": "calendar", "lead_min": lead_min}, **extra)


DENTIST = timed("Dentist", at(15, 15))  # 3:15 to 4:00 PM


def shown(entity: EntityData | None, now: datetime, a: Activity | None = None):
    class Ha:
        def entity(self, entity_id):
            return entity if entity_id == AGENDA_TODAY else None

    return select((a or activity(),), Ha(), now)


# ---- the model ------------------------------------------------------------------------------------


def test_the_lead_defaults_to_thirty_minutes_and_stays_between_five_and_a_hundred_eighty():
    assert Activity(id="n", name="N", enabled=True, entity=AGENDA_TODAY, template={"type": "calendar"}
                    ).template.lead_min == 30
    for ok in (5, 180):
        assert activity(ok).template.lead_min == ok
    for bad in (4, 181, 0, -5, 30.5, "30"):
        with pytest.raises(ValidationError):
            activity(bad)


def test_a_calendar_activity_reads_agenda_today_and_nothing_else():
    with pytest.raises(ValidationError, match="agenda.today"):
        ActivityPatch(name="N", enabled=True, entity="calendar.family", template={"type": "calendar", "lead_min": 30},
                      active_when=None)


# ---- when it shows --------------------------------------------------------------------------------


def test_it_appears_lead_minutes_before_the_event_and_not_a_second_earlier():
    entity = agenda(DENTIST)
    assert next_up(entity.attributes, at(14, 44, 59), 30) is None
    got = next_up(entity.attributes, at(14, 45), 30)
    assert got.summary == "Dentist" and got.minutes == 30


def test_a_shorter_lead_appears_later():
    assert next_up(agenda(DENTIST).attributes, at(14, 45), 10) is None
    assert next_up(agenda(DENTIST).attributes, at(15, 5), 10).minutes == 10


def test_the_countdown_rounds_up_so_it_reads_one_until_the_start_and_never_zero_before_it():
    attrs = agenda(DENTIST).attributes
    assert next_up(attrs, at(15, 13, 30), 30).minutes == 2
    assert next_up(attrs, at(15, 14, 1), 30).minutes == 1
    assert next_up(attrs, at(15, 14, 59), 30).minutes == 1


def test_at_the_start_it_reads_now_for_five_minutes_then_hides():
    attrs = agenda(DENTIST).attributes
    assert next_up(attrs, at(15, 15), 30) == NextUp("Dentist", at(15, 15), at(16), 0)
    assert next_up(attrs, at(15, 19, 59), 30).minutes == 0
    assert next_up(attrs, at(15, 20), 30) is None


def test_a_short_event_hides_when_it_ends_not_after_the_tail():
    attrs = agenda(timed("Quick call", at(15, 15), 3)).attributes
    assert next_up(attrs, at(15, 17), 30).minutes == 0
    assert next_up(attrs, at(15, 18), 30) is None


def test_all_day_events_never_get_a_chip():
    holiday = Event("Holiday", at(0), at(0) + timedelta(days=1), True)
    assert next_up(agenda(holiday).attributes, at(9), 30) is None


def test_of_overlapping_events_the_one_starting_soonest_shows_and_a_now_tail_holds_until_it_expires():
    first, second = timed("Standup", at(9, 0)), timed("Planning", at(9, 10))
    attrs = agenda(second, first).attributes
    assert next_up(attrs, at(8, 40), 30).summary == "Standup"
    assert next_up(attrs, at(9, 3), 30).summary == "Standup"  # in its Now tail; Planning is also inside its lead
    assert next_up(attrs, at(9, 5), 30).summary == "Planning"  # the tail has expired: the next event
    assert next_up(attrs, at(9, 10), 30).minutes == 0


def test_a_missing_or_malformed_events_attribute_shows_nothing():
    for attrs in ({}, {"events": None}, {"events": "x"}, {"events": [{"summary": "No times"}, 7]}):
        assert next_up(attrs, at(15), 30) is None


# ---- the probe through the board's selection -------------------------------------------------------


def test_the_activity_is_selected_only_inside_the_window():
    assert isinstance(shown(agenda(DENTIST), at(14, 44)), Inactive)
    assert isinstance(shown(agenda(DENTIST), at(14, 45)), Selected)
    assert isinstance(shown(agenda(DENTIST), at(15, 20)), Inactive)
    assert isinstance(shown(agenda(), at(15)), Inactive)


def test_an_unavailable_agenda_is_skipped_with_a_reason():
    got = shown(None, at(15))
    assert isinstance(got, Inactive) and "not available" in got.reasons[0].text


# ---- when the header must look again ---------------------------------------------------------------


def test_before_the_window_the_next_look_is_when_the_chip_appears():
    assert next_change_in(agenda(DENTIST).attributes, at(14, 0), 30) == 45 * 60
    assert next_change_in(agenda(DENTIST).attributes, at(14, 44, 30), 30) == 30


def test_while_counting_down_the_next_look_is_the_next_minute_boundary():
    attrs = agenda(DENTIST).attributes
    assert next_change_in(attrs, at(14, 50, 0), 30) == 60  # 25 min out: the label turns 24 in a minute
    assert next_change_in(attrs, at(14, 50, 45), 30) == 15
    assert countdown_step(attrs, at(14, 50, 45), 30) == 25 and countdown_step(attrs, at(14, 51, 0), 30) == 24


def test_at_the_start_the_next_look_is_the_end_of_the_now_tail_and_then_the_end_of_the_event_if_sooner():
    assert next_change_in(agenda(DENTIST).attributes, at(15, 15), 30) == 5 * 60
    assert next_change_in(agenda(timed("Quick", at(15, 15), 3)).attributes, at(15, 15), 30) == 3 * 60


def test_with_nothing_left_to_show_there_is_no_next_look():
    assert next_change_in(agenda(DENTIST).attributes, at(15, 20), 30) is None
    assert next_change_in({}, at(15), 30) is None


def test_the_header_wakes_at_each_minute_boundary_and_before_the_chip_has_appeared():
    h = header(activity(), ha=IslandHa(agenda__today=agenda(DENTIST)))
    assert h.next_change(at(14, 0)) == 45 * 60  # nothing shown yet: wake when the chip appears
    assert h.next_change(at(14, 50, 45)) == 15
    assert h.next_change(at(15, 15)) == 5 * 60
    assert h.next_change(at(15, 21)) is None


def test_the_header_key_changes_each_minute_of_the_countdown_and_not_within_one():
    h = header(activity(), ha=IslandHa(agenda__today=agenda(DENTIST)))
    assert h.key(at(14, 50, 10)) == h.key(at(14, 50, 50))
    assert h.key(at(14, 50, 50)) != h.key(at(14, 51, 10))
    assert h.key(at(15, 15, 1)) != h.key(at(15, 14, 30))  # Now is its own look


# ---- how it draws -----------------------------------------------------------------------------------


def island(now: datetime, event: Event = DENTIST, clock: bool = True):
    return header(activity(), ha=IslandHa(agenda__today=agenda(event)), clock=clock).pose(now, None).island


def texts(now: datetime, event: Event = DENTIST) -> list[T]:
    return [p for p in island(now, event).content.prims if isinstance(p, T)]


def test_the_template_is_registered_for_the_header():
    assert "calendar" in TEMPLATES and "calendar" in RENDERERS


def test_the_lone_island_reads_the_title_over_the_countdown_and_the_start_time():
    title, lead, rest = texts(at(14, 50))
    assert (title.s, lead.s, rest.s) == ("Dentist", "in 25 min", " · 3:15 PM")
    assert lead.color != GOLD and rest.x > lead.x


def test_the_countdown_turns_gold_at_five_minutes_and_under():
    assert texts(at(15, 9, 59))[1].color != GOLD and texts(at(15, 9, 59))[1].s == "in 6 min"
    assert texts(at(15, 10))[1].color == GOLD and texts(at(15, 10))[1].s == "in 5 min"
    assert texts(at(15, 13))[1].color == GOLD


def test_at_the_start_it_reads_now_in_gold_until_the_end_time():
    _, lead, rest = texts(at(15, 16))
    assert (lead.s, rest.s, lead.color) == ("Now", " · until 4:00 PM", GOLD)


def test_a_long_countdown_reads_hours_and_minutes():
    h = header(activity(120), ha=IslandHa(agenda__today=agenda(timed("Flight", at(15, 15))))).pose(at(14, 0), None)
    assert [p.s for p in h.island.content.prims if isinstance(p, T)][1] == "in 1 h 15 min"


def test_a_three_hour_lead_reads_hours_and_minutes():
    h = header(activity(180), ha=IslandHa(agenda__today=agenda(timed("Flight", at(15, 15))))).pose(at(12, 30), None)
    assert [p.s for p in h.island.content.prims if isinstance(p, T)][1] == "in 2 h 45 min"


def test_a_long_title_is_ellipsized_and_the_ink_keeps_its_padding():
    long = timed("A very long appointment title that cannot fit " * 4, at(15, 15))
    pose = island(at(14, 50), long)
    assert texts(at(14, 50), long)[0].s.endswith("…")
    assert content_insets(pose.geometry, pose.content).ok()


@pytest.mark.parametrize("clock", [True, False])
@pytest.mark.parametrize("now", [at(14, 50), at(15, 13), at(15, 16)])
def test_the_islands_ink_keeps_its_padding_with_the_clock_on_and_off(now, clock):
    pose = island(now, clock=clock)
    assert content_insets(pose.geometry, pose.content).ok()


def test_the_pair_form_is_the_title_over_the_countdown_line():
    form = cal_template.pair(activity(), agenda(DENTIST), at(14, 50), TZ, NO_LOGOS)
    drawn = form.draw(Geometry(300, 900)).prims
    assert [p.s for p in drawn if isinstance(p, T)] == ["Dentist", "in 25 min · 3:15 PM"]


def test_the_compact_shows_the_glyph_with_the_minutes_then_the_glyph_alone():
    tiers = cal_template.compact(activity(), agenda(DENTIST), at(14, 50), TZ, NO_LOGOS)
    assert len(tiers) == 2 and tiers[0].w > tiers[1].w
    valued = [p for p in tiers[0].draw(Geometry(700, 700 + tiers[0].w)).prims if isinstance(p, T)]
    assert [p.s for p in valued] == ["25 min"] and valued[0].color != GOLD
    assert not [p for p in tiers[1].draw(Geometry(700, 700 + tiers[1].w)).prims if isinstance(p, T)]


def test_the_compact_value_is_gold_when_soon_and_reads_now_at_the_start():
    def value(now):
        tier = cal_template.compact(activity(), agenda(DENTIST), now, TZ, NO_LOGOS)[0]
        (t,) = [p for p in tier.draw(Geometry(700, 700 + tier.w)).prims if isinstance(p, T)]
        return t.s, t.color

    assert value(at(15, 12)) == ("3 min", GOLD) and value(at(15, 16)) == ("Now", GOLD)


def test_a_compact_tier_is_picked_for_the_room_beside_a_primary():
    form = cal_template.pair(activity(), agenda(DENTIST), at(14, 50), TZ, NO_LOGOS)
    tiers = cal_template.compact(activity(), agenda(DENTIST), at(14, 50), TZ, NO_LOGOS)
    assert pick_tier(FRAME, form, tiers) is tiers[0]
