"""ESPN's scoreboard and teams JSON as typed values: every league's recorded shapes, and the entity-id contract.

The attribute mapping this feeds is Team Tracker's (see test_sports_attributes.py), so `Event` keeps what it reads:
the status `period` and `shortDetail`, the competitors' home/away, abbreviations, scores, colours and logos.

Team Tracker reference: vasqued2/ha-teamtracker, custom_components/teamtracker/set_values.py at commit
629ca3c11209e88860851aedfbf69f720f7cb97a (2026-09-23): `quarter` is the status `period`, `clock` the status type's
`shortDetail`, taken from the competition's status first and the event's second; colours are `"#"+color`,
`"#"+alternateColor`; the logo is `team.logo`, else `team.logos[0].href`."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from director.sports.ids import LEAGUES, parse_sports_id, sports_id
from director.sports.parse import SportsParseError, parse_scoreboard, parse_teams
from tests.sports_fixtures import body, derive, load, raw


def events(name: str):
    return {e.id: e for e in parse_scoreboard(raw(name))}


# ---- ids ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("league", LEAGUES)
def test_an_id_round_trips_for_every_league(league) -> None:
    assert parse_sports_id(sports_id(league, 18)) == (league, 18)


@pytest.mark.parametrize("bad", [
    "sports.nba_0", "sports.nba_abc", "sports.nba_", "sports.nba_-3", "sports.nba_018", "sports.nba_1234567",
    "sports.soccer_18", "sports.NBA_18", "sports.nba_18 ", "sports.nba_18\n", "sensor.nba_18", "sports.nba",
    "sports.ncaab_18", "weather.rain", "", "sports.nba_1.5",
])
def test_a_malformed_id_is_not_a_team(bad) -> None:
    assert parse_sports_id(bad) is None


# ---- scoreboards -------------------------------------------------------------------------------------------------

def test_a_final_nba_game_has_its_two_competitors_in_espns_home_away_terms() -> None:
    game = events("nba_post")["401910111"]  # NY at HOU
    assert (game.state, game.period, game.short_detail) == ("post", 4, "Final")
    assert game.start == datetime(2026, 12, 15, 1, 30, tzinfo=timezone.utc)
    home, away = game.competitor("10"), game.competitor("18")
    assert (home.home_away, home.abbr, home.score, home.name) == ("home", "HOU", "107", "Houston Rockets")
    assert (away.home_away, away.abbr, away.score, away.name) == ("away", "NY", "113", "New York Knicks")
    assert away.colors == ("#1d428a", "#f58426")
    assert away.logo == "https://a.espncdn.com/i/teamlogos/nba/500/scoreboard/ny.png"


def test_the_team_lookup_finds_nobody_for_a_team_that_is_not_playing() -> None:
    assert events("nba_post")["401910111"].competitor("1") is None


def test_an_overtime_nba_game_keeps_its_fifth_period() -> None:
    game = events("nba_ot")["401910102"]
    assert (game.state, game.period) == ("post", 5)


@pytest.mark.parametrize("event_id, period, detail", [
    ("401892928", 3, "Final"), ("401892927", 5, "Final/SO"), ("401892926", 4, "Final/OT"),
])
def test_nhl_regulation_overtime_and_shootout_finals(event_id, period, detail) -> None:
    game = events("nhl_post")[event_id]
    assert (game.state, game.period, game.short_detail) == ("post", period, detail)


def test_the_nfl_overtime_final_and_the_extra_innings_final() -> None:
    assert events("nfl_post")["401873113"].period == 5
    extras = events("mlb_post")["401817116"]
    assert (extras.period, extras.short_detail) == (10, "Final/10")


def test_scheduled_games_are_pre_with_their_start_time() -> None:
    for name in ("mlb_pre", "wnba_pre"):
        found = parse_scoreboard(raw(name))
        assert found and {e.state for e in found} == {"pre"}
        assert all(e.start.tzinfo is not None for e in found)


def test_a_cancelled_game_reads_as_post_with_zero_scores() -> None:
    game = events("mlb_post")["401817103"]
    assert game.state == "post"
    assert {c.score for c in game.competitors} == {"0"}


def test_an_in_progress_game_is_in() -> None:
    doc = derive(load("nba_post"), "401910111", state="in", period=2, short_detail="5:00 - 2nd", display_clock="5:00")
    game = {e.id: e for e in parse_scoreboard(body(doc))}["401910111"]
    assert (game.state, game.period, game.short_detail) == ("in", 2, "5:00 - 2nd")


def test_a_bad_event_is_skipped_and_the_rest_survive() -> None:
    doc = load("nba_post")
    del doc["events"][0]["competitions"][0]["competitors"][0]["team"]
    doc["events"].insert(0, "garbage")
    got = parse_scoreboard(body(doc))
    assert [e.id for e in got] == ["401910105"]


def test_an_event_with_an_unknown_state_is_skipped() -> None:
    doc = derive(load("nba_post"), "401910111", state="post")
    doc["events"][0]["competitions"][0]["status"]["type"]["state"] = "halftime-ish"
    assert [e.id for e in parse_scoreboard(body(doc))] == ["401910105"]


@pytest.mark.parametrize("junk", [b"", b"not json", b"[]", b"{}", b'{"events": 3}', b'{"events": null}'])
def test_a_body_that_is_not_a_scoreboard_raises(junk) -> None:
    with pytest.raises(SportsParseError):
        parse_scoreboard(junk)


def test_a_scoreboard_with_no_games_is_valid_and_empty() -> None:
    assert parse_scoreboard(b'{"events": []}') == ()


def test_colours_that_are_not_six_hex_digits_are_dropped() -> None:
    doc = load("nba_post")
    team = doc["events"][0]["competitions"][0]["competitors"][0]["team"]
    team["color"], team["alternateColor"] = "zzz", "ABCDEF"
    game = {e.id: e for e in parse_scoreboard(body(doc))}["401910111"]
    assert game.competitor("10").colors == ("#ABCDEF",)


def test_a_missing_logo_falls_back_to_the_logos_list_then_none() -> None:
    doc = load("nba_post")
    team = doc["events"][0]["competitions"][0]["competitors"][0]["team"]
    del team["logo"]
    team["logos"] = [{"href": "https://a.espncdn.com/i/teamlogos/nba/500/hou.png"}]
    first = {e.id: e for e in parse_scoreboard(body(doc))}["401910111"].competitor("10")
    assert first.logo == "https://a.espncdn.com/i/teamlogos/nba/500/hou.png"
    del team["logos"]
    assert {e.id: e for e in parse_scoreboard(body(doc))}["401910111"].competitor("10").logo is None


# ---- teams -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("league", LEAGUES)
def test_every_leagues_teams_parse_with_id_abbreviation_name_and_logo(league) -> None:
    teams = parse_teams(raw(f"{league}_teams"))
    assert len(teams) == 4
    for t in teams:
        assert t.id.isdigit() and t.abbr and t.name
        assert t.logo is not None and t.logo.startswith("https://a.espncdn.com/")


def test_the_knicks_are_team_18() -> None:
    by_id = {t.id: t for t in parse_teams(raw("nba_teams"))}
    assert (by_id["18"].abbr, by_id["18"].name) == ("NY", "New York Knicks")


def test_inactive_teams_are_dropped() -> None:
    doc = load("nba_teams")
    doc["sports"][0]["leagues"][0]["teams"][0]["team"]["isActive"] = False
    assert len(parse_teams(body(doc))) == 3


def test_a_team_with_no_name_is_skipped() -> None:
    doc = load("nba_teams")
    del doc["sports"][0]["leagues"][0]["teams"][0]["team"]["displayName"]
    assert len(parse_teams(body(doc))) == 3


@pytest.mark.parametrize("junk", [b"", b"nope", b"{}", b'{"sports": []}', b'{"sports": [{"leagues": []}]}'])
def test_a_body_that_is_not_a_teams_list_raises(junk) -> None:
    with pytest.raises(SportsParseError):
        parse_teams(junk)
