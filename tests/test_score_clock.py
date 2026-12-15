"""The scorebug's period label and game clock, from ESPN's `shortDetail` as both sources carry it.

Real `shortDetail` strings come through the built-in source from `tests/fixtures/sports/` (derived live statuses on a
recorded event); Home Assistant Team Tracker entities are plain attribute dicts (`sport`, `league`, `quarter`, `clock`,
as in vasqued2/ha-teamtracker set_values.py at 629ca3c1)."""

from __future__ import annotations

from types import MappingProxyType

import pytest

from director.card.header.templates.score_clock import period_clock
from director.ha import EntityData
from director.sports.attributes import team_tracker_entity
from director.sports.parse import parse_scoreboard
from tests.sports_fixtures import body, derive, load

# league → (fixture, event, tracked team); each fixture event is a recorded game whose status is rewritten.
GAMES = {"nba": ("nba_post", "401910111", "18"), "wnba": ("wnba_post", "401857145", "18"),
         "nfl": ("nfl_post", "401873113", "28"), "nhl": ("nhl_post", "401892928", "10"),
         "mlb": ("mlb_post", "401817116", "26")}


def builtin(league: str, state: str, period: int, detail: str) -> EntityData:
    fixture, event_id, team = GAMES[league]
    doc = derive(load(fixture), event_id, state=state, period=period, short_detail=detail)
    return team_tracker_entity(league, parse_scoreboard(body(doc)), team, frozenset())


def tracker(state: str, **attrs) -> EntityData:
    return EntityData(state, MappingProxyType(attrs), None)


BUILTIN = [
    # basketball: the game clock only, the period as Q1–Q4 then OT
    ("nba", "in", 2, "5:00 - 2nd", ("Q2", "5:00")),
    ("nba", "in", 4, "42.3 - 4th", ("Q4", "42.3")),
    ("nba", "in", 2, "Halftime", ("HALF", "")),
    ("nba", "in", 1, "End of 1st", ("END Q1", "")),
    ("nba", "in", 5, "2:11 - OT", ("OT", "2:11")),
    ("nba", "in", 6, "3:00 - 2OT", ("2OT", "3:00")),
    ("nba", "post", 5, "Final/OT", ("FINAL", "")),
    ("nba", "post", 4, "Final", ("FINAL", "")),
    ("wnba", "in", 3, "7:30 - 3rd", ("Q3", "7:30")),
    ("wnba", "in", 4, "End of 3rd", ("END Q3", "")),
    ("wnba", "pre", 0, "5/7 - 7:30 PM EDT", ("PRE", "7:30 PM")),
    # football
    ("nfl", "in", 1, "13:45 - 1st", ("Q1", "13:45")),
    ("nfl", "in", 2, "Halftime", ("HALF", "")),
    ("nfl", "in", 4, "End of 4th", ("END Q4", "")),
    ("nfl", "in", 5, "10:00 - OT", ("OT", "10:00")),
    ("nfl", "post", 5, "Final/OT", ("FINAL", "")),
    # hockey: P1–P3, OT, shootout
    ("nhl", "in", 2, "12:41 - 2nd", ("P2", "12:41")),
    ("nhl", "in", 1, "End of 1st", ("END P1", "")),
    ("nhl", "in", 3, "0:09 - 3rd", ("P3", "0:09")),
    ("nhl", "in", 4, "3:21 - OT", ("OT", "3:21")),
    ("nhl", "in", 5, "SO", ("SO", "")),
    ("nhl", "post", 5, "Final/SO", ("FINAL", "")),
    # baseball: the half-inning as an arrow and the inning, no clock
    ("mlb", "in", 5, "Top 5th", ("▲5", "")),
    ("mlb", "in", 5, "Bot 5th", ("▼5", "")),
    ("mlb", "in", 7, "Bottom 7th", ("▼7", "")),
    ("mlb", "in", 10, "Top 10th", ("▲10", "")),
    ("mlb", "in", 5, "Mid 5th", ("MID 5", "")),
    ("mlb", "in", 3, "End 3rd", ("END 3", "")),
    ("mlb", "in", 4, "Rain Delay", ("DELAY", "")),
    ("mlb", "post", 10, "Final/10", ("FINAL", "")),
    ("mlb", "pre", 1, "2/19 - 1:05 PM EST", ("PRE", "1:05 PM")),
    ("mlb", "pre", 1, "TBD", ("PRE", "TBD")),
]


@pytest.mark.parametrize("league, state, period, detail, want", BUILTIN)
def test_the_built_in_source_reads_as_a_sport_aware_label_and_clock(league, state, period, detail, want) -> None:
    got = builtin(league, state.lower(), period, detail)
    assert period_clock(got) == want


TRACKER = [
    # Team Tracker sets `sport` and `league` (`league` upper case) and may leave the quarter as a string
    (dict(sport="basketball", league="NBA", quarter=2, clock="5:00 - 2nd"), ("Q2", "5:00")),
    (dict(sport="basketball", league="NBA", quarter="3", clock="12:41"), ("Q3", "12:41")),
    (dict(sport="football", league="NFL", quarter=3, clock="Halftime"), ("HALF", "")),
    (dict(sport="hockey", league="NHL", quarter=3, clock="12:41"), ("P3", "12:41")),
    (dict(sport="hockey", league="NHL", quarter=4, clock="2:00"), ("OT", "2:00")),
    (dict(sport="baseball", league="MLB", quarter=9, clock="Top 9th"), ("▲9", "")),
    (dict(sport="basketball", league="NCAAM", quarter=2, clock="12:34 - 2nd Half"), ("H2", "12:34")),
    (dict(sport="basketball", league="NCAAM", quarter=1, clock="End of 1st Half"), ("END H1", "")),
    (dict(sport="basketball", league="NCAAM", quarter=2, clock="End of 2nd Half"), ("END H2", "")),
    (dict(sport="basketball", league="NCAAM", quarter=3, clock="4:00 - OT"), ("OT", "4:00")),
    # the league alone is enough
    (dict(league="NHL", quarter=2, clock="12:41 - 2nd"), ("P2", "12:41")),
    (dict(league="nba", quarter=1, clock="End of 1st"), ("END Q1", "")),
    # an unknown sport keeps what it was sent, minus the ` - …` suffix, and never cuts a token in half
    (dict(quarter="P2", clock="12:41"), ("P2", "12:41")),
    (dict(sport="soccer", league="MLS", quarter=2, clock="45'+2'"), ("2", "45'+2'")),
    (dict(sport="soccer", league="MLS", quarter=1, clock="30' - 1st Half"), ("1", "30'")),
    (dict(sport="rugby", league="URC", quarter=1, clock="Halftime"), ("HALF", "")),
    (dict(sport="curling", quarter=1, clock="Weather Hold"), ("1", "Weather")),
    (dict(sport="curling", quarter=1, clock="Delayed Start"), ("DELAY", "")),
    (dict(sport="curling", quarter=1, clock="Extraordinary"), ("1", "")),
    (dict(sport="basketball", league="NBA", quarter=2, clock="nonsense here"), ("2", "nonsense")),
    (dict(), ("LIVE", "")),
    (dict(quarter=None, clock=None), ("LIVE", "")),
    (dict(quarter=True, clock=["x"]), ("LIVE", "")),
]


@pytest.mark.parametrize("attrs, want", TRACKER, ids=[str(a) for a, _ in TRACKER])
def test_a_team_tracker_entity_reads_the_same_way_and_unknowns_fall_back(attrs, want) -> None:
    assert period_clock(tracker("IN", **attrs)) == want


@pytest.mark.parametrize("attrs", [dict(sport="basketball", league="NBA", quarter=4, clock="Final"), dict(), dict(quarter=3)])
def test_a_final_is_final_with_no_clock_whatever_the_attributes(attrs) -> None:
    assert period_clock(tracker("POST", **attrs)) == ("FINAL", "")


def test_a_state_that_is_neither_live_nor_scheduled_nor_final_names_itself() -> None:
    assert period_clock(tracker("NOT_FOUND")) == ("NOT_FOUND", "")


def test_the_label_never_exceeds_the_eight_characters_the_island_has_room_for() -> None:
    assert len(period_clock(tracker("IN", quarter="a very long period", clock="x"))[0]) <= 8
