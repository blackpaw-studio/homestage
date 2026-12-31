"""`briefing.day`: today's events, tomorrow's first and tonight's games, joined from the pollers. All invented."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from director.activities.model import BRIEFING_DAY
from director.agenda.events import Event
from director.agenda.poller import DayEvents
from director.briefing.day import BriefingDay
from director.briefing.games import games_today
from director.briefing.model import DayBriefing, Game
from director.ha import EntityData
from director.sports.attributes import team_tracker_entity
from director.sports.parse import Competitor
from director.sports.parse import Event as Match
from tests.fakes import FakeClock

NY = ZoneInfo("America/New_York")
NOW = datetime(2027, 1, 20, 12, 0, tzinfo=NY)
OWLS, FOXES, HARES, MOLES = ("1", "Owls"), ("2", "Foxes"), ("3", "Hares"), ("4", "Moles")


def at(hour: int, minute: int = 0, day: int = 20) -> datetime:
    return datetime(2027, 1, day, hour, minute, tzinfo=NY)


def side(team: tuple[str, str], home_away: str) -> Competitor:
    return Competitor(team[0], home_away, team[1][:3].upper(), team[1], "0", (), None)


def match(id: str, home, away, start: datetime, state: str = "pre") -> Match:
    return Match(id, start, state, None, "", (side(home, "home"), side(away, "away")))


class Sports:
    def __init__(self, *matches: Match) -> None:
        self.matches = matches
        self.listeners: list = []

    def entity(self, entity_id: str):
        league, team = entity_id.removeprefix("sports.").split("_")
        return team_tracker_entity(league, self.matches, team, ())

    def add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)


class Agenda:
    def __init__(self, *events: Event, loaded: int = 1, listed: int = 1) -> None:
        self.found = DayEvents(events, loaded, listed)
        self.listeners: list = []

    def day_events(self) -> DayEvents:
        return self.found

    def add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)


def follow(team: str, enabled: bool = True, kind: str = "score") -> SimpleNamespace:
    return SimpleNamespace(entity=team, enabled=enabled, template=SimpleNamespace(type=kind))


def settings(*activities, rules=()) -> SimpleNamespace:
    return SimpleNamespace(activities=activities, rules=rules)


def games(current, sports: Sports) -> tuple[Game, ...]:
    return games_today(current, sports.entity, NOW, NY)


def briefing(today: Agenda, tomorrow: Agenda | None = None, sports: Sports | None = None,
             current=None) -> BriefingDay:
    return BriefingDay(today, tomorrow or Agenda(), sports or Sports(), lambda: current or settings(),
                       FakeClock(NOW), lambda: NY)


def day_of(source: BriefingDay) -> DayBriefing:
    return source.entity(BRIEFING_DAY).attributes["day"]


def timed(summary: str, start: datetime, hours: int = 1) -> Event:
    return Event(summary, start, start + timedelta(hours=hours), False)


def all_day(summary: str, day: int = 21, days: int = 1) -> Event:
    return Event(summary, at(0, day=day), at(0, day=day + days), True)


# ---- tonight's games ------------------------------------------------------------------------------


def test_followed_teams_games_later_today_are_listed_soonest_first_and_titled_from_their_side():
    sports = Sports(match("a", OWLS, FOXES, at(20)), match("b", MOLES, HARES, at(19)))

    got = games(settings(follow("sports.nba_1"), follow("sports.nba_3")), sports)

    assert got == (Game("Hares at Moles", at(19)), Game("Foxes at Owls", at(20)))


def test_a_game_between_two_followed_teams_appears_once():
    sports = Sports(match("a", OWLS, FOXES, at(20)))

    got = games(settings(follow("sports.nba_2"), follow("sports.nba_1")), sports)

    assert got == (Game("Foxes at Owls", at(20)),)


@pytest.mark.parametrize(("start", "state"), [
    (at(11), "in"), (at(9), "post"), (at(11, 59), "pre"), (at(12), "pre"), (at(19, day=21), "pre"),
])
def test_a_game_that_is_live_finished_past_its_start_or_not_today_is_left_out(start, state):
    assert games(settings(follow("sports.nba_1")), Sports(match("a", OWLS, FOXES, start, state))) == ()


def test_today_is_the_homes_day_not_the_feeds():
    utc_tomorrow = at(21).astimezone(ZoneInfo("UTC"))

    got = games(settings(follow("sports.nba_1")), Sports(match("a", OWLS, FOXES, utc_tomorrow)))

    assert [g.start.hour for g in got] == [21]


def test_disabled_activities_rule_only_teams_and_other_entities_are_ignored():
    sports = Sports(match("a", OWLS, FOXES, at(20)))
    rule = SimpleNamespace(enabled=True, trigger=SimpleNamespace(type="sports", team="sports.nba_1"))
    current = settings(follow("sports.nba_1", enabled=False), follow("sensor.team_tracker"), rules=(rule,))

    assert games(current, sports) == ()


@pytest.mark.parametrize("sports", [Sports(), SimpleNamespace(entity=lambda _: None)])
def test_a_team_with_no_game_or_no_scoreboard_adds_nothing(sports):
    assert games(settings(follow("sports.nba_1")), sports) == ()


# ---- the day --------------------------------------------------------------------------------------


def test_the_entity_carries_the_days_events_and_counts_those_left():
    ended, running = timed("Run", at(9)), timed("Lunch", at(11, 30))
    sports = Sports(match("a", OWLS, FOXES, at(20)))

    entity = briefing(Agenda(ended, running), sports=sports,
                      current=settings(follow("sports.nba_1"))).entity(BRIEFING_DAY)

    assert entity.state == "1"
    assert entity.attributes["day"] == DayBriefing((ended, running), True, None, (Game("Foxes at Owls", at(20)),))


def test_it_answers_only_for_its_own_id():
    assert briefing(Agenda()).entity("agenda.today") is None


def test_an_empty_loaded_day_is_not_the_same_as_no_calendars():
    assert day_of(briefing(Agenda())).today == ()


@pytest.mark.parametrize("today", [Agenda(loaded=0, listed=0), Agenda(loaded=0, listed=2)])
def test_with_no_calendars_or_all_stale_there_is_no_today(today):
    source = briefing(today)

    assert day_of(source).today is None and not day_of(source).all_loaded
    assert source.entity(BRIEFING_DAY).state == "0"


def test_one_of_two_calendars_stale_keeps_the_events_but_not_all_loaded():
    got = day_of(briefing(Agenda(timed("Run", at(14)), loaded=1, listed=2)))

    assert len(got.today) == 1 and not got.all_loaded


def test_tomorrows_first_timed_event_beats_an_all_day_one():
    first, later = timed("Swim", at(8, day=21)), timed("Piano", at(17, day=21))

    got = day_of(briefing(Agenda(), Agenda(all_day("Trip"), first, later)))

    assert got.tomorrow == first


def test_an_event_running_past_midnight_is_not_tomorrows_first():
    overnight, swim = timed("Party", at(23), hours=3), timed("Swim", at(8, day=21))

    assert day_of(briefing(Agenda(), Agenda(overnight, swim))).tomorrow == swim
    assert day_of(briefing(Agenda(), Agenda(overnight))).tomorrow is None


def test_without_a_timed_event_tomorrow_is_the_first_all_day_one():
    trip = all_day("Trip", day=20, days=3)

    assert day_of(briefing(Agenda(), Agenda(trip, all_day("Visit")))).tomorrow == trip


def test_stale_calendars_give_no_tomorrow():
    assert day_of(briefing(Agenda(), Agenda(loaded=0))).tomorrow is None


def test_listeners_hear_both_days_and_the_scores_until_removed():
    today, tomorrow, sports = Agenda(), Agenda(), Sports()
    source = briefing(today, tomorrow, sports)
    heard: list = []

    remove = source.add_listener(lambda: heard.append(1))
    for part in (today, tomorrow, sports):
        part.listeners[0]()
    remove()

    assert len(heard) == 3 and not (today.listeners or tomorrow.listeners or sports.listeners)


@pytest.mark.parametrize(("home_away", "title"), [
    ("home", "Foxes at Owls"), ("away", "Owls at Foxes"), ("", "Owls vs Foxes"),
])
def test_a_games_title_puts_the_away_team_first_and_says_vs_only_when_unknown(home_away, title):
    entity = team_tracker_entity("nba", (match("a", OWLS, FOXES, at(20)),), "1", ())
    known = EntityData(entity.state, {**entity.attributes, "team_homeaway": home_away}, None)

    got = games(settings(follow("sports.nba_1")), SimpleNamespace(entity=lambda _: known))

    assert got == (Game(title, at(20)),)
