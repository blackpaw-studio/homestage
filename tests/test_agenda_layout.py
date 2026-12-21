"""The agenda card: what it says (content from `agenda.today`) and where it puts it (pure draw ops), on a fake
measure where every glyph is half its size wide. Invariants, not pixels."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from director.agenda.events import Event, to_attr
from director.card.agenda_layout import BOTTOM, HERO, MARGIN, MAX_ROWS, RIGHT, TOP, layout_agenda
from director.card.agenda_state import agenda_content
from director.card.delivery_layout import BOLD, FRAME, SEMIBOLD
from director.card.layout import GOLD, TEXT, TEXT2, Text
from director.ha import EntityData

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 21, 9, 42, tzinfo=NY)
LONG = "Quarterly planning offsite with the whole extended leadership group and partners " * 3


def measure(s: str, size: float, weight: int) -> float:
    return len(s) * size / 2


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 21, hour, minute, tzinfo=NY)


def timed(title: str, start: datetime, mins: int = 60) -> Event:
    return Event(title, start, start + timedelta(minutes=mins), False)


def all_day(title: str) -> Event:
    return Event(title, at(0), at(0) + timedelta(days=1), True)


def entity(*events: Event) -> EntityData:
    return EntityData(str(len(events)), {"events": [to_attr(e) for e in events]})


def ops_for(*events: Event, now: datetime = NOW) -> tuple[Text, ...]:
    return layout_agenda(agenda_content(entity(*events), now, NY), measure)


def by_text(ops) -> dict[str, Text]:
    return {o.s: o for o in ops}


def extent(op: Text) -> float:
    return op.x + measure(op.s, op.size, op.weight)


DAY = (all_day("Holiday"), timed("School run", at(8, 30), 30), timed("Standup", at(9, 30), 30),
       timed("Lunch", at(12)), timed("Dentist", at(15, 15), 45), timed("Dinner", at(19), 120))


# ---- content ----------------------------------------------------------------------------------


def test_the_date_is_the_weekday_month_and_day():
    assert agenda_content(entity(), NOW, NY).date == "Monday, December 21"


def test_an_event_in_progress_is_the_hero_with_its_minutes_left():
    hero = agenda_content(entity(*DAY), NOW, NY).hero
    assert (hero.status, hero.detail, hero.title) == ("Now", " · 18 min left", "Standup")


def test_minutes_left_rounds_up_and_never_reads_zero():
    event = Event("Call", at(9), NOW + timedelta(seconds=20), False)
    assert agenda_content(entity(event), NOW, NY).hero.detail == " · 1 min left"


def test_a_long_event_in_progress_reads_hours_and_minutes_left():
    event = Event("Workshop", at(9), at(11, 5), False)
    assert agenda_content(entity(event), NOW, NY).hero.detail == " · 1 h 23 min left"


def test_without_one_in_progress_the_next_timed_event_is_the_hero_with_its_start():
    hero = agenda_content(entity(*DAY), at(11), NY).hero
    assert (hero.status, hero.detail, hero.title) == ("Next", " · 12:00 PM", "Lunch")


def test_past_events_are_never_listed_and_the_hero_is_not_repeated_in_the_rows():
    c = agenda_content(entity(*DAY), NOW, NY)
    assert [r.title for r in c.rows] == ["Lunch", "Dentist", "Dinner"]
    assert [(r.title, r.when) for r in c.rows][1] == ("Dentist", "3:15 PM")


def test_a_second_event_in_progress_is_not_listed_with_its_past_start():
    overlap = (timed("Review", at(9, 0), 90), timed("Standup", at(9, 30), 30), timed("Lunch", at(12)))  # by start, as polled
    c = agenda_content(entity(*overlap), NOW, NY)
    assert c.hero.title == "Review"  # the one that started first
    assert [r.title for r in c.rows] == ["Lunch"]  # only what is still ahead


def test_all_day_events_are_one_row_unless_they_are_all_there_is():
    assert agenda_content(entity(*DAY), NOW, NY).all_day == ("Holiday",)
    only = agenda_content(entity(all_day("Holiday"), all_day("Trash day")), NOW, NY)
    assert (only.hero.status, only.hero.detail, only.hero.title) == ("Today", "", "Holiday, Trash day")
    assert only.all_day == () and only.rows == ()


def test_all_day_events_remain_when_every_timed_event_has_ended():
    c = agenda_content(entity(all_day("Holiday"), timed("Early", at(8), 30)), NOW, NY)
    assert c.hero.status == "Today" and c.hero.title == "Holiday"


def test_no_events_or_no_entity_is_a_date_alone():
    for data in (entity(), None, entity(timed("Early", at(8), 30))):
        c = agenda_content(data, NOW, NY)
        assert c.hero is None and c.rows == () and c.all_day == ()


# ---- layout -----------------------------------------------------------------------------------


def test_the_day_reads_date_then_hero_then_all_day_and_timed_rows_with_times_on_the_right():
    ops = ops_for(*DAY)
    t = by_text(ops)
    assert t["Monday, December 21"].color == TEXT2
    assert (t["Now"].color, t[" · 18 min left"].color) == (GOLD, TEXT2)
    assert t["Standup"].weight == BOLD and t["Standup"].size == HERO
    assert t["Holiday"].x == MARGIN and t["All day"].align == "right" and t["All day"].x == RIGHT
    assert t["12:00 PM"].align == "right" and t["12:00 PM"].base == t["Lunch"].base
    ys = [t[s].base for s in ("Monday, December 21", "Now", "Standup", "Holiday", "Lunch", "Dentist", "Dinner")]
    assert ys == sorted(ys) and len(set(ys)) == len(ys)


def test_gold_is_only_the_status_word_and_bold_only_the_hero_title():
    ops = ops_for(*DAY)
    assert [o.s for o in ops if o.color == GOLD] == ["Now"]
    assert [o.s for o in ops if o.weight == BOLD] == ["Standup"]
    assert {o.weight for o in ops if o.weight != BOLD} == {SEMIBOLD}
    assert len({o.size for o in ops if o.weight != BOLD}) <= 2  # the row size and the small size, plus the hero


def test_everything_but_the_times_shares_one_left_edge():
    ops = ops_for(*DAY)
    lefts = [o for o in ops if o.align == "left" and o.s not in (" · 18 min left",)]
    assert {o.x for o in lefts if o.weight != BOLD} == {MARGIN}
    (hero,) = [o for o in ops if o.weight == BOLD]
    assert abs(hero.x - MARGIN) <= 4  # optically on the margin, its big letters pulled in


def test_a_busy_day_lists_three_timed_rows_then_how_many_more_remain():
    busy = (*DAY, timed("Review", at(16, 30)), timed("Gym", at(17, 30)), timed("Call", at(18, 30)))
    t = by_text(ops_for(*busy))
    assert [s for s in ("Lunch", "Dentist", "Review", "Gym", "Call", "Dinner") if s in t] == ["Lunch", "Dentist", "Review"]
    assert t["3 more today"].color == TEXT2


def test_one_event_left_is_the_hero_and_the_date_alone():
    ops = ops_for(timed("Dentist", at(15, 15)))
    assert [o.s for o in ops] == ["Monday, December 21", "Next", " · 3:15 PM", "Dentist"]


def test_the_all_day_row_gives_way_to_a_hero_that_shows_the_same_names():
    ops = ops_for(all_day("Holiday"), all_day("Trash day"))
    assert [o.s for o in ops] == ["Monday, December 21", "Today", "Holiday, Trash day"]


def test_several_all_day_events_that_do_not_fit_collapse_to_first_and_a_count():
    names = [f"Anniversary {i}" for i in range(4)]
    ops = ops_for(timed("Dentist", at(15, 15)), *(all_day(n) for n in names))
    row = next(o for o in ops if o.s.startswith(names[0]))
    assert row.s == f"{names[0]} and 3 more"


def test_a_long_hero_title_wraps_to_two_lines_then_ellipsizes():
    ops = ops_for(timed(LONG, at(15, 15)))
    hero = [o for o in ops if o.weight == BOLD]
    assert len(hero) == 2 and hero[0].base < hero[1].base
    assert all(extent(o) <= RIGHT for o in hero) and hero[1].s.endswith("…")
    assert hero[0].x == hero[1].x


def test_a_hero_that_fits_one_line_stays_one_line_at_the_hero_size():
    (hero,) = [o for o in ops_for(timed("Dentist", at(15, 15))) if o.weight == BOLD]
    assert hero.size == HERO


def test_a_list_row_is_one_line_and_never_runs_into_its_time():
    ops = ops_for(timed("Standup", at(9, 30), 30), timed(LONG, at(15, 15)))
    row = next(o for o in ops if o.s.endswith("…"))
    time = next(o for o in ops if o.s == "3:15 PM")
    assert row.base == time.base and extent(row) < time.x - measure(time.s, time.size, time.weight)


@pytest.mark.parametrize("hero", ["Dentist", LONG])
def test_nothing_is_painted_below_the_bottom_margin_on_the_busiest_day(hero):
    events = (all_day("Holiday"), all_day("Trash day"), timed(hero, at(9, 30)),
              *(timed(f"Event {i}", at(10 + i)) for i in range(8)))
    ops = ops_for(*events)
    assert max(o.base for o in ops) <= BOTTOM
    shown = [o for o in ops if o.align == "right" and o.s != "All day"]
    assert len(shown) <= MAX_ROWS
    more = next(o for o in ops if o.s.endswith(" more today"))
    assert int(more.s.split()[0]) == 8 - len(shown)  # every timed event is a row or counted


def test_the_block_sits_below_the_header_and_inside_the_frame():
    for events in (DAY, (timed("Dentist", at(15, 15)),), ()):
        ops = ops_for(*events)
        assert min(o.base - o.size * 0.73 for o in ops) >= TOP and max(o.base for o in ops) <= BOTTOM < FRAME


def test_a_short_block_is_centred_a_touch_above_the_middle():
    ops = ops_for(timed("Dentist", at(15, 15)))
    top, bottom = min(o.base - o.size * 0.73 for o in ops), max(o.base for o in ops)
    above, below = top - TOP, BOTTOM - bottom
    assert below > above > 0  # sits lower than the top, higher than the middle
