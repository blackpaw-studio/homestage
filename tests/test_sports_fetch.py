"""The ESPN requests: one URL per league, and failures that name a status or an exception type, never a URL."""

from __future__ import annotations

from datetime import date

import pytest

from director.app_icons.fetch import FetchFailed
from director.http_get import Reply
from director.sports.fetch import SportsFetchFailed, day_scoreboard_fetch, scoreboard_fetch, teams_fetch
from director.sports.ids import LEAGUES

BASE = "https://site.api.espn.com/apis/site/v2/sports"
PATHS = {"nba": "basketball/nba", "wnba": "basketball/wnba", "nfl": "football/nfl", "mlb": "baseball/mlb",
         "nhl": "hockey/nhl"}


class Get:
    def __init__(self, reply: Reply | Exception) -> None:
        self.reply, self.urls = reply, []

    async def __call__(self, url: str) -> Reply:
        self.urls.append(url)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.mark.parametrize("league", LEAGUES)
async def test_the_scoreboard_url_is_the_leagues_plain_scoreboard(league) -> None:
    get = Get(Reply(200, b"{}"))
    assert await scoreboard_fetch(get)(league) == b"{}"
    assert get.urls == [f"{BASE}/{PATHS[league]}/scoreboard"]


@pytest.mark.parametrize("league", LEAGUES)
async def test_a_dated_scoreboard_asks_for_that_date(league) -> None:
    get = Get(Reply(200, b"{}"))
    assert await day_scoreboard_fetch(get)(league, date(2027, 1, 5)) == b"{}"
    assert get.urls == [f"{BASE}/{PATHS[league]}/scoreboard?dates=20270105"]


async def test_a_dated_scoreboard_refuses_an_unknown_league_and_reports_a_bad_status() -> None:
    get = Get(Reply(400, b""))
    with pytest.raises(ValueError):
        await day_scoreboard_fetch(get)("soccer", date(2027, 1, 5))
    assert get.urls == []
    with pytest.raises(SportsFetchFailed, match="HTTP 400"):
        await day_scoreboard_fetch(get)("nba", date(2027, 1, 5))


@pytest.mark.parametrize("league", LEAGUES)
async def test_the_teams_url_asks_for_every_team_in_one_page(league) -> None:
    get = Get(Reply(200, b"{}"))
    await teams_fetch(get)(league)
    assert get.urls == [f"{BASE}/{PATHS[league]}/teams?limit=100"]


@pytest.mark.parametrize("fetch", [scoreboard_fetch, teams_fetch])
async def test_an_unknown_league_is_refused_before_any_request(fetch) -> None:
    get = Get(Reply(200, b"{}"))
    with pytest.raises(ValueError):
        await fetch(get)("soccer")
    assert get.urls == []


@pytest.mark.parametrize("fetch", [scoreboard_fetch, teams_fetch])
@pytest.mark.parametrize("failure, text", [
    (Reply(503, b"<html>http://secret.example/x?key=1</html>"), "HTTP 503"),
    (Reply(404, b""), "HTTP 404"),
    (FetchFailed("TimeoutError"), "TimeoutError"),
    (FetchFailed("too large"), "too large"),
])
async def test_a_failure_says_what_happened_and_never_holds_a_url_or_the_body(fetch, failure, text) -> None:
    with pytest.raises(SportsFetchFailed) as caught:
        await fetch(Get(failure))("nba")
    assert str(caught.value) == text
    assert "http" not in str(caught.value).lower().replace("http ", "")
