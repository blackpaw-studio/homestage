"""The built-in source's entity, in Team Tracker's shape: which game a team shows, which side it takes, and the
attributes the scorebug reads.

Team Tracker reference: vasqued2/ha-teamtracker, custom_components/teamtracker/set_values.py at commit
629ca3c11209e88860851aedfbf69f720f7cb97a (2026-09-23). Per state it sets `state` PRE/IN/POST from the ESPN status,
`quarter` = the status `period` and `clock` = the status type's `shortDetail` (for every state), `team_*` for the
tracked team and `opponent_*` for the other, with `team_homeaway` the ESPN `homeAway`, `*_abbr` the abbreviation,
`*_score` the score string, `*_colors` = ["#"+color, "#"+alternateColor], `*_logo` = `team.logo`, `date` the start.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from director.activities.probe import probe
from director.card.header.shapes import T
from director.sports.attributes import team_tracker_entity
from director.sports.parse import parse_scoreboard
from tests.sports_fixtures import body, derive, load, raw
from tests.test_header_island import TIMES, Ha, header
from tests.test_header_score import game, score_activity

KNICKS, ROCKETS = "18", "10"
NOW = datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc)
NONE: frozenset[str] = frozenset()


def entity(doc_or_name, team: str = KNICKS, lingering: frozenset[str] = NONE, league: str = "nba"):
    data = raw(doc_or_name) if isinstance(doc_or_name, str) else body(doc_or_name)
    return team_tracker_entity(league, parse_scoreboard(data), team, lingering)


def live(period: int = 2, detail: str = "5:00 - 2nd", **over):
    doc = derive(load("nba_post"), "401910111", state="in", period=period, short_detail=detail, scores=("55", "60"))
    return entity(doc, **over)


def test_the_tracked_team_is_team_and_its_opponent_is_opponent_whichever_side_it_plays() -> None:
    away = entity("nba_post", KNICKS)  # NY is away at HOU
    assert (away.attributes["team_abbr"], away.attributes["opponent_abbr"]) == ("NY", "HOU")
    assert (away.attributes["team_homeaway"], away.attributes["opponent_homeaway"]) == ("away", "home")
    home = entity("nba_post", ROCKETS)  # the same game from HOU's side
    assert (home.attributes["team_abbr"], home.attributes["opponent_abbr"]) == ("HOU", "NY")
    assert (home.attributes["team_homeaway"], home.attributes["opponent_homeaway"]) == ("home", "away")


def test_scores_follow_the_tracked_team_not_espns_order() -> None:
    got = live().attributes  # derived: HOU (home, listed first) 55, NY 60
    assert (got["team_score"], got["opponent_score"]) == ("60", "55")


def test_a_final_game_carries_team_trackers_attributes() -> None:
    got = entity("nba_post")
    assert got.state == "POST"
    assert dict(got.attributes) == {
        "league": "nba", "team_id": "18", "opponent_id": "10", "team_name": "New York Knicks",
        "opponent_name": "Houston Rockets", "team_abbr": "NY", "opponent_abbr": "HOU", "team_score": "113",
        "opponent_score": "107", "team_homeaway": "away", "opponent_homeaway": "home",
        "team_colors": ["#1d428a", "#f58426"], "opponent_colors": ["#ce0e2d", "#000000"],
        "team_logo": "https://a.espncdn.com/i/teamlogos/nba/500/scoreboard/ny.png",
        "opponent_logo": "https://a.espncdn.com/i/teamlogos/nba/500/scoreboard/hou.png",
        "quarter": 4, "clock": "Final", "date": "2026-12-15T01:30:00+00:00", "show_final": False,
    }


def test_the_live_period_and_clock_are_the_status_period_and_short_detail() -> None:
    got = live(period=3, detail="9:41 - 3rd")
    assert (got.state, got.attributes["quarter"], got.attributes["clock"]) == ("IN", 3, "9:41 - 3rd")


def test_a_team_not_on_the_scoreboard_is_not_found_and_never_shows_a_final() -> None:
    got = entity("nba_post", "1", lingering=frozenset({"401910111"}))
    assert got.state == "NOT_FOUND"
    assert dict(got.attributes) == {"league": "nba", "team_id": "1", "show_final": False}


def test_an_empty_scoreboard_is_not_found() -> None:
    assert team_tracker_entity("nba", (), KNICKS, NONE).state == "NOT_FOUND"


def test_show_final_is_set_only_for_the_lingering_game() -> None:
    assert entity("nba_post", lingering=frozenset({"401910111"})).attributes["show_final"] is True
    assert entity("nba_post", lingering=frozenset({"401910105"})).attributes["show_final"] is False


# ---- which of a team's games ------------------------------------------------------------------------------------

def double(*, first: dict, second: dict, lingering: frozenset[str] = NONE):
    """Two NY games on one board: the NY-at-HOU event and a copy of it with another id, start and status."""
    doc = load("nba_post")
    twin = load("nba_post")["events"][0]
    twin["id"] = twin["competitions"][0]["id"] = "999"
    doc["events"] = [doc["events"][0], twin]
    doc = derive(doc, "401910111", **first)
    doc = derive(doc, "999", **second)
    return entity(doc, lingering=lingering)


EARLY, LATE = NOW, NOW + timedelta(hours=4)


def test_a_live_game_beats_every_other_game_of_the_team() -> None:
    got = double(first={"state": "post", "start": EARLY}, second={"state": "in", "period": 1, "start": LATE})
    assert got.state == "IN"


def test_a_lingering_final_beats_a_later_scheduled_game() -> None:
    got = double(first={"state": "post", "start": EARLY}, second={"state": "pre", "start": LATE},
                 lingering=frozenset({"401910111"}))
    assert (got.state, got.attributes["show_final"]) == ("POST", True)


def test_a_finished_game_with_no_linger_gives_way_to_the_next_scheduled_one() -> None:
    got = double(first={"state": "post", "start": EARLY}, second={"state": "pre", "start": LATE})
    assert (got.state, got.attributes["date"]) == ("PRE", "2026-12-15T06:00:00+00:00")


def test_the_earliest_of_several_scheduled_games_shows() -> None:
    got = double(first={"state": "pre", "start": LATE}, second={"state": "pre", "start": EARLY})
    assert got.attributes["date"] == "2026-12-15T02:00:00+00:00"


def test_with_only_finals_the_latest_shows() -> None:
    got = double(first={"state": "post", "start": EARLY}, second={"state": "post", "start": LATE})
    assert got.attributes["date"] == "2026-12-15T06:00:00+00:00"


# ---- the scorebug reads it the way it reads Home Assistant's -----------------------------------------------------

def island_texts(ha_entity, clock: bool = True) -> list[tuple[str, float]]:
    pose = header(score_activity(), ha=Ha(sensor__game=ha_entity), clock=clock).pose(TIMES["9:14"], None)
    return [(p.s, round(p.x, 1)) for p in pose.island.content.prims if isinstance(p, T)]


@pytest.mark.parametrize("clock", [True, False])
def test_the_built_in_scorebug_draws_the_same_as_a_home_assistant_one_for_the_same_game(clock) -> None:
    built = live()
    ha_shaped = game(
        "IN", team_score="60", opponent_score="55", team_abbr="NY", opponent_abbr="HOU", quarter=2,
        clock="5:00 - 2nd", sport="basketball", league="NBA", team_colors=["#1d428a", "#f58426"], opponent_colors=["#ce0e2d", "#000000"],
        team_logo=built.attributes["team_logo"], opponent_logo=built.attributes["opponent_logo"])
    assert island_texts(built, clock) == island_texts(ha_shaped, clock)


def test_the_tracked_team_draws_on_the_left_and_its_opponent_on_the_right() -> None:
    xs = {s: x for s, x in island_texts(live(), clock=False)}
    assert xs["NY"] < xs["HOU"] and xs["6"] < xs["5"]  # abbreviations and the leading digit of each score


def test_a_live_game_is_active_by_default_and_a_scheduled_one_is_not() -> None:
    activity = score_activity()
    now = TIMES["9:14"]
    assert probe(activity, live(), now).active is True
    pre = entity(derive(load("nba_post"), "401910111", state="pre", start=NOW + timedelta(hours=1)))
    assert probe(activity, pre, now).active is False
