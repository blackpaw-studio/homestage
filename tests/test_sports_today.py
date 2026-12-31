"""Today's games for the briefing, fetched by date: ESPN keeps the undated board on last night until later in the
day. Fake clock and scripted fetches: no network, no sleeping. All teams invented."""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from director.activities.model import BRIEFING_DAY
from director.agenda.poller import DayEvents
from director.briefing.day import BriefingDay
from director.briefing.wanted import briefing_sports
from director.rules import CardSource
from director.sports.fetch import SportsFetchFailed
from director.sports.poller import SportsScores
from director.sports.today import POLL_S, RETRY_S, STALE_S, DatedFirst, TodayScores
from tests.fakes import FakeClock, settle

NY = ZoneInfo("America/New_York")
MORNING = datetime(2027, 1, 20, 7, 0, tzinfo=NY)
OWLS, FOXES, HARES, MOLES = ("1", "Owls"), ("2", "Foxes"), ("3", "Hares"), ("4", "Moles")
TEAM, HOCKEY = "sports.nba_1", "sports.nhl_3"
JAN19, JAN20, JAN21 = date(2027, 1, 19), date(2027, 1, 20), date(2027, 1, 21)


def at(hour: int, minute: int = 0, day: int = 20, zone=NY) -> datetime:
    return datetime(2027, 1, day, hour, minute, tzinfo=zone)


def game(id: str, home, away, start: datetime, state: str = "pre") -> dict:
    sides = [{"homeAway": where, "score": "0",
              "team": {"id": team[0], "abbreviation": team[1][:3].upper(), "displayName": team[1]}}
             for where, team in (("home", home), ("away", away))]
    status = {"period": 0, "type": {"state": state, "shortDetail": ""}}
    stamp = start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    return {"id": id, "date": stamp, "competitions": [{"status": status, "competitors": sides}]}


def board(*games: dict) -> bytes:
    return json.dumps({"events": list(games)}).encode()


LAST_NIGHT = board(game("old", OWLS, FOXES, at(20, day=19), "post"))
TONIGHT = board(game("new", OWLS, HARES, at(19)))


class Dated:
    """A fake dated scoreboard: what (league, date) answers, every request made, and a switch to fail them all."""

    def __init__(self, boards: dict | None = None) -> None:
        self.boards = dict(boards or {})
        self.calls: list[tuple[str, date]] = []
        self.failing = False

    async def __call__(self, league: str, day: date) -> bytes:
        self.calls.append((league, day))
        if self.failing:
            raise SportsFetchFailed("HTTP 500")
        return self.boards.get((league, day), board())


class Agenda:
    def day_events(self) -> DayEvents:
        return DayEvents((), 0, 0)

    def add_listener(self, listener):
        return lambda: None


def follow(*teams: str):
    activities = tuple(SimpleNamespace(entity=t, enabled=True, template=SimpleNamespace(type="score")) for t in teams)
    return SimpleNamespace(activities=activities, rules=(), sources=())


class Rig:
    def __init__(self, dated: Dated, *teams: str, start: datetime = MORNING, zone=NY, undated: bytes = LAST_NIGHT):
        self.clock, self.dated, self.zone = FakeClock(start), dated, zone
        self.teams = set(teams)
        self.undated = undated

        async def live(league: str) -> bytes:
            return self.undated

        wanted = lambda: frozenset(self.teams)  # noqa: E731
        self.live = SportsScores(live, self.clock, wanted)
        self.today = TodayScores(dated, self.clock, lambda: self.zone, wanted)
        self.day = BriefingDay(Agenda(), Agenda(), DatedFirst(self.today, self.live),
                               lambda: follow(*sorted(self.teams)), self.clock, lambda: self.zone)
        self.tasks: list[asyncio.Task] = []

    async def start(self, *pollers) -> None:
        for poller in pollers or (self.live, self.today):
            self.tasks.append(asyncio.create_task(poller.run()))
        await settle()

    def games(self) -> list[str]:
        return [g.title for g in self.day.entity(BRIEFING_DAY).attributes["day"].games]


@pytest.fixture
async def rig_for():
    rigs: list[Rig] = []

    async def make(dated: Dated, *teams: str, **kwargs) -> Rig:
        rig = Rig(dated, *(teams or (TEAM,)), **kwargs)
        rigs.append(rig)
        await rig.start()
        return rig

    yield make
    for rig in rigs:
        for task in rig.tasks:
            task.cancel()
        await asyncio.gather(*rig.tasks, return_exceptions=True)


async def test_with_the_undated_board_still_on_last_night_todays_games_are_listed(rig_for) -> None:
    rig = await rig_for(Dated({("nba", JAN20): TONIGHT}))

    assert rig.games() == ["Hares at Owls"]
    assert rig.dated.calls == [("nba", JAN20)]
    assert rig.live.entity(TEAM).state == "POST"  # the score header still reads the undated board


async def test_it_is_polled_every_fifteen_minutes(rig_for) -> None:
    rig = await rig_for(Dated({("nba", JAN20): TONIGHT}))

    await rig.clock.advance(POLL_S - 1)
    assert len(rig.dated.calls) == 1
    await rig.clock.advance(1)
    assert len(rig.dated.calls) == 2


async def test_at_local_midnight_the_new_date_is_fetched_and_yesterdays_games_go(rig_for) -> None:
    dated = Dated({("nba", JAN20): board(game("late", OWLS, FOXES, at(23, 59))),
                   ("nba", JAN21): board(game("next", OWLS, MOLES, at(19, day=21)))})
    rig = await rig_for(dated, start=at(23, 55))
    before = rig.today.entity(TEAM)

    await rig.clock.advance(5 * 60)

    assert dated.calls == [("nba", JAN20), ("nba", JAN21)]
    assert before.attributes["opponent_name"] == "Foxes"
    assert rig.today.entity(TEAM).attributes["opponent_name"] == "Moles" and rig.games() == ["Moles at Owls"]


async def test_one_days_games_are_never_shown_on_another_even_before_the_next_fetch_succeeds(rig_for) -> None:
    dated = Dated({("nba", JAN20): TONIGHT})
    rig = await rig_for(dated, start=at(23, 55))
    dated.failing = True

    await rig.clock.advance(5 * 60)

    assert dated.calls[-1] == ("nba", JAN21) and rig.today.entity(TEAM) is None


@pytest.mark.parametrize(("zone", "dates"), [
    ("America/Los_Angeles", [JAN20, JAN21]), ("Europe/London", [JAN19, JAN20]),
    ("Asia/Tokyo", [JAN19, JAN20]), ("America/Chicago", [JAN20, JAN21]), ("America/New_York", [JAN20]),
])
async def test_every_eastern_date_the_local_day_touches_is_asked(rig_for, zone, dates) -> None:
    local = ZoneInfo(zone)

    rig = await rig_for(Dated(), start=at(7, zone=local), zone=local)

    assert rig.dated.calls == [("nba", d) for d in dates]


async def test_a_local_day_over_two_eastern_dates_keeps_only_its_own_games(rig_for) -> None:
    london = ZoneInfo("Europe/London")
    dated = Dated({("nba", JAN19): board(game("a", OWLS, FOXES, at(20, day=19))),  # 01:00 on the 20th in London
                   ("nba", JAN20): board(game("b", HARES, MOLES, at(14)),  # 19:00 on the 20th
                                         game("c", OWLS, FOXES, at(20)))})  # 01:00 on the 21st

    rig = await rig_for(dated, TEAM, "sports.nba_3", start=at(0, 30, zone=london), zone=london)

    assert rig.games() == ["Foxes at Owls", "Moles at Hares"]
    assert [g.start for g in rig.day.entity(BRIEFING_DAY).attributes["day"].games] == [at(20, day=19), at(14)]


async def test_a_move_to_another_zone_refetches(rig_for) -> None:
    rig = await rig_for(Dated())
    rig.zone = ZoneInfo("America/Los_Angeles")

    rig.today.wake()
    await settle()

    assert rig.dated.calls[1:] == [("nba", JAN20), ("nba", JAN21)]


async def test_a_failing_dated_fetch_leaves_the_score_entities_alone_and_backs_off(rig_for) -> None:
    dated = Dated()
    dated.failing = True
    live = board(game("g", OWLS, FOXES, at(6), "in"))
    rig = await rig_for(dated, undated=live)
    heard: list = []
    rig.live.add_listener(lambda: heard.append(1))

    await rig.clock.advance(RETRY_S)
    await rig.clock.advance(2 * RETRY_S - 1)

    assert len(dated.calls) == 2  # after one minute, then two
    assert rig.live.entity(TEAM).state == "IN" and not heard
    assert rig.games() == []


async def test_with_no_dated_data_the_undated_boards_games_today_are_listed_once(rig_for) -> None:
    dated = Dated()
    dated.failing = True

    rig = await rig_for(dated, TEAM, "sports.nba_3", undated=TONIGHT)

    assert rig.games() == ["Hares at Owls"]


async def test_no_game_today_by_date_beats_an_undated_board_that_still_lists_one(rig_for) -> None:
    rig = await rig_for(Dated(), undated=TONIGHT)

    assert rig.live.entity(TEAM).state == "PRE" and rig.today.entity(TEAM).state == "NOT_FOUND"
    assert rig.games() == []


async def test_last_nights_game_still_live_does_not_hide_todays(rig_for) -> None:
    london = ZoneInfo("Europe/London")
    dated = Dated({("nba", JAN19): board(game("late", OWLS, FOXES, at(23, day=19, zone=london), "in")),
                   ("nba", JAN20): board(game("next", OWLS, MOLES, at(19, zone=london)))})

    rig = await rig_for(dated, start=at(0, 30, zone=london), zone=london)

    assert rig.games() == ["Moles at Owls"]


async def test_the_briefing_hears_new_games_fetched_by_date() -> None:
    rig = Rig(Dated({("nba", JAN20): TONIGHT}), TEAM)
    heard: list = []
    rig.day.add_listener(lambda: heard.append(rig.games()))

    await rig.start(rig.today)

    assert heard == [["Hares at Owls"]]
    for task in rig.tasks:
        task.cancel()
    await asyncio.gather(*rig.tasks, return_exceptions=True)


async def test_a_failure_keeps_the_last_games_until_they_are_stale(rig_for) -> None:
    dated = Dated({("nba", JAN20): TONIGHT})
    rig = await rig_for(dated)
    dated.failing = True

    await rig.clock.advance(STALE_S)
    assert rig.games() == ["Hares at Owls"]
    await rig.clock.advance(1)
    assert rig.games() == [] and rig.today.entity(TEAM) is None


async def test_listeners_hear_the_games_arrive_and_go_stale(rig_for) -> None:
    dated = Dated({("nba", JAN20): TONIGHT})
    rig = Rig(dated, TEAM)
    heard: list = []
    rig.today.add_listener(lambda: heard.append(rig.today.entity(TEAM) is not None))
    await rig.start(rig.today)
    dated.failing = True

    await rig.clock.advance(STALE_S + 1)

    assert heard == [True, False]
    for task in rig.tasks:
        task.cancel()
    await asyncio.gather(*rig.tasks, return_exceptions=True)


async def test_nothing_is_fetched_until_something_is_wanted_and_a_league_followed_later_is_fetched(rig_for) -> None:
    dated = Dated({("nhl", JAN20): board(game("h", HARES, MOLES, at(19)))})
    rig = Rig(dated)
    rig.teams = set()
    await rig.start()
    await rig.clock.advance(2 * POLL_S)
    assert dated.calls == []

    rig.teams = {TEAM}
    rig.today.wake()
    await settle()
    assert dated.calls == [("nba", JAN20)]

    rig.teams = {TEAM, HOCKEY}
    rig.live.wake()
    rig.today.wake()
    await settle()
    assert dated.calls == [("nba", JAN20), ("nhl", JAN20)] and rig.games() == ["Moles at Hares"]

    rig.teams = set()
    rig.today.wake()
    await settle()
    await rig.clock.advance(24 * 3600)
    assert len(dated.calls) == 2
    for task in rig.tasks:
        task.cancel()
    await asyncio.gather(*rig.tasks, return_exceptions=True)


def test_the_briefing_wants_followed_teams_only_while_there_is_a_briefing_card() -> None:
    card = CardSource.model_validate({"id": "m", "name": "Morning", "kind": "card", "card": {
        "title": "Morning", "layout": "briefing", "briefing": {"temperature_unit": "celsius"}}})
    followed = follow(TEAM, "sensor.team_tracker")
    off = SimpleNamespace(entity=HOCKEY, enabled=False, template=SimpleNamespace(type="score"))
    activities = (*followed.activities, off)

    assert briefing_sports(SimpleNamespace(activities=activities, sources=())) == frozenset()
    assert briefing_sports(SimpleNamespace(activities=activities, sources=(card,))) == {TEAM}
