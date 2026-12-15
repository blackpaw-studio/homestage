"""GET /api/sports/teams: ESPN's team list for one league, proxied and cached by the director for a day.

Fake clock and a scripted fetch: no network, no waiting."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from director.api import build_api_app
from director.api_sports import install_sports
from director.sports.fetch import SportsFetchFailed
from director.sports.teams import TEAMS_TTL_S, TeamsDirectory
from tests.fakes import FakeClock, settle
from tests.sports_fixtures import raw

HOST = "127.0.0.1:8780"
START = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


class _Control:
    def status(self):
        return {}

    async def play_now(self, source_id=None, duration_min=None):
        pass

    async def stop(self):
        pass

    async def skip_today(self):
        pass


class Espn:
    """A fake teams fetch: a reply per call (bytes, or an exception); the last one repeats. `gate` holds replies back."""

    def __init__(self, *replies, gate: asyncio.Event | None = None) -> None:
        self.replies, self.calls, self.gate = list(replies), [], gate

    async def __call__(self, league: str) -> bytes:
        self.calls.append(league)
        if self.gate is not None:
            await self.gate.wait()
        reply = self.replies[min(len(self.calls), len(self.replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply


class Rig:
    def __init__(self, aiohttp_client, espn: Espn) -> None:
        self.espn, self.clock = espn, FakeClock(START)
        self._aiohttp_client = aiohttp_client

    async def client(self, **headers):
        app = build_api_app(_Control(), allowed_hosts=[HOST])
        install_sports(app, TeamsDirectory(self.espn, self.clock))
        return await self._aiohttp_client(app, headers={"Host": HOST, **headers})


@pytest.fixture
def rig(aiohttp_client):
    return lambda *replies, **kw: Rig(aiohttp_client, Espn(*replies, **kw))


async def test_a_leagues_teams_come_back_sorted_by_name_with_id_abbreviation_and_logo(rig) -> None:
    client = await rig(raw("nba_teams")).client()
    resp = await client.get("/api/sports/teams", params={"league": "nba"})
    assert resp.status == 200
    teams = await resp.json()
    assert [t["name"] for t in teams] == ["Atlanta Hawks", "Boston Celtics", "Brooklyn Nets", "New York Knicks"]
    knicks = teams[-1]
    assert set(knicks) == {"id", "abbr", "name", "logo"}
    assert (knicks["id"], knicks["abbr"]) == ("18", "NY") and knicks["logo"].startswith("https://a.espncdn.com/")


async def test_the_list_is_cached_for_a_day_then_fetched_again(rig) -> None:
    r = rig(raw("nba_teams"))
    client = await r.client()
    for _ in range(3):
        assert (await client.get("/api/sports/teams", params={"league": "nba"})).status == 200
    assert r.espn.calls == ["nba"]
    await r.clock.advance(TEAMS_TTL_S - 1)
    await client.get("/api/sports/teams", params={"league": "nba"})
    assert len(r.espn.calls) == 1
    await r.clock.advance(1)
    await client.get("/api/sports/teams", params={"league": "nba"})
    assert len(r.espn.calls) == 2


async def test_each_league_has_its_own_cache_entry(rig) -> None:
    r = rig(raw("nba_teams"))
    client = await r.client()
    await client.get("/api/sports/teams", params={"league": "nba"})
    await client.get("/api/sports/teams", params={"league": "nhl"})
    assert r.espn.calls == ["nba", "nhl"]


async def test_requests_that_arrive_while_a_fetch_is_in_flight_share_it(rig) -> None:
    gate = asyncio.Event()
    r = rig(raw("nba_teams"), gate=gate)
    client = await r.client()
    first = asyncio.create_task(client.get("/api/sports/teams", params={"league": "nba"}))
    second = asyncio.create_task(client.get("/api/sports/teams", params={"league": "nba"}))
    await settle()
    gate.set()
    got = await asyncio.gather(first, second)
    assert [g.status for g in got] == [200, 200] and r.espn.calls == ["nba"]


async def test_a_failed_fetch_serves_the_stale_list_and_is_tried_again_on_the_next_request(rig) -> None:
    r = rig(raw("nba_teams"), SportsFetchFailed("HTTP 503"), raw("nba_teams"))
    client = await r.client()
    await client.get("/api/sports/teams", params={"league": "nba"})
    await r.clock.advance(TEAMS_TTL_S)
    stale = await client.get("/api/sports/teams", params={"league": "nba"})
    assert stale.status == 200 and len(await stale.json()) == 4 and len(r.espn.calls) == 2
    await client.get("/api/sports/teams", params={"league": "nba"})
    assert len(r.espn.calls) == 3  # the failure was not cached as a fresh answer


async def test_a_failed_fetch_with_nothing_cached_is_a_502_and_is_not_cached(rig) -> None:
    r = rig(SportsFetchFailed("HTTP 503"), raw("nba_teams"))
    client = await r.client()
    bad = await client.get("/api/sports/teams", params={"league": "nba"})
    assert bad.status == 502 and (await bad.json())["error"] == "teams_failed"
    good = await client.get("/api/sports/teams", params={"league": "nba"})
    assert good.status == 200


@pytest.mark.parametrize("junk", [b"<html>nope</html>", b"{}", b'{"sports": [{"leagues": [{"teams": []}]}]}'])
async def test_an_unusable_answer_is_a_502_too(rig, junk) -> None:
    client = await rig(junk).client()
    assert (await client.get("/api/sports/teams", params={"league": "nba"})).status == 502


@pytest.mark.parametrize("params", [{"league": "soccer"}, {"league": "NBA"}, {"league": ""}, {}, {"league": "nba/../x"}])
async def test_an_unknown_or_missing_league_is_a_400_and_asks_espn_nothing(rig, params) -> None:
    r = rig(raw("nba_teams"))
    resp = await (await r.client()).get("/api/sports/teams", params=params)
    assert resp.status == 400 and (await resp.json())["error"] == "unknown_league" and r.espn.calls == []


async def test_a_request_on_a_disallowed_host_is_refused_like_the_settings_api(rig) -> None:
    r = rig(raw("nba_teams"))
    resp = await (await r.client(Host="evil.example:8780")).get("/api/sports/teams", params={"league": "nba"})
    assert resp.status == 403 and r.espn.calls == []
