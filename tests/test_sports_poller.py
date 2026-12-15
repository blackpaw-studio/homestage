"""The built-in scores poller: one request per wanted league, a cadence that follows the games, the 30 minute final
linger, and staleness. Fake clock and a scripted fetch: no network, no sleeping."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone

import pytest

from director.ha import EntityData
from director.rules import HaStateTrigger, SportsTrigger
from director.sports.fetch import SportsFetchFailed
from director.sports.poller import (
    IDLE_S, LINGER_S, LIVE_S, SOON_S, STALE_AFTER_POLLS, SportsScores, wanted_sports,
)
from tests.fakes import FakeClock, settle
from tests.sports_fixtures import body, derive, load

START = datetime(2026, 12, 15, 22, 0, tzinfo=timezone.utc)
LEAD = timedelta(minutes=15)
KNICKS, HOU = "sports.nba_18", "sports.nba_10"
NHL_TEAM = "sports.nhl_10"  # Montreal, in the NHL fixture
GAME = "401910111"  # NY at HOU in the NBA fixture
HOCKEY = "401892928"  # EDM at MTL


def nba(state: str, start: datetime, period: int = 0, detail: str | None = None, scores=("0", "0")) -> bytes:
    return body(derive(load("nba_post"), GAME, state=state, period=period, short_detail=detail, start=start,
                       scores=scores))


def nhl(state: str, start: datetime, period: int = 0) -> bytes:
    return body(derive(load("nhl_post"), HOCKEY, state=state, period=period, start=start))


class Espn:
    """A fake ESPN: what each league answers now (bytes, or an exception to raise), and every request made."""

    def __init__(self, **leagues) -> None:
        self.replies = dict(leagues)
        self.calls: list[str] = []

    def set(self, league: str, reply) -> None:
        self.replies[league] = reply

    async def __call__(self, league: str) -> bytes:
        self.calls.append(league)
        reply = self.replies[league]
        if isinstance(reply, Exception):
            raise reply
        return reply

    def count(self, league: str) -> int:
        return self.calls.count(league)


class Espn_wrap:
    """The same fake ESPN behind a different fetch function (its calls and replies are still `inner`'s)."""

    def __init__(self, inner: Espn, fetch) -> None:
        self.inner, self._fetch = inner, fetch

    async def __call__(self, league: str) -> bytes:
        return await self._fetch(league)


class Rig:
    def __init__(self, espn: Espn, wanted: set[str]) -> None:
        self.clock = FakeClock(START)
        self.espn, self.wanted = espn, set(wanted)
        self.scores = SportsScores(espn, self.clock, lambda: frozenset(self.wanted))
        self.heard = 0
        self.scores.add_listener(self._hear)
        self.task: asyncio.Task | None = None

    def _hear(self) -> None:
        self.heard += 1

    async def start(self) -> "Rig":
        self.task = asyncio.create_task(self.scores.run())
        await settle()
        return self

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    def entity(self, entity_id: str = KNICKS) -> EntityData | None:
        return self.scores.entity(entity_id)

    async def after(self, seconds: float) -> None:
        await self.clock.advance(seconds)


@pytest.fixture
async def rig_for():
    rigs: list[Rig] = []

    async def make(espn: Espn, wanted=(KNICKS,)) -> Rig:
        rig = Rig(espn, set(wanted))
        rigs.append(rig)
        return await rig.start()

    yield make
    for rig in rigs:
        await rig.stop()


def hours(n: float) -> datetime:
    return START + timedelta(hours=n)


# ---- what is polled -----------------------------------------------------------------------------------------------

async def test_nothing_is_fetched_while_nothing_wants_a_league_until_something_does(rig_for) -> None:
    espn = Espn(nba=nba("pre", hours(5)))
    rig = await rig_for(espn, wanted=())
    await rig.after(7200)
    assert espn.calls == [] and rig.entity() is None
    rig.wanted = {KNICKS}
    rig.scores.wake()
    await settle()
    assert espn.calls == ["nba"] and rig.entity().state == "PRE"


async def test_a_league_nobody_wants_is_never_fetched_and_one_request_serves_every_team_in_a_league(rig_for) -> None:
    espn = Espn(nba=nba("pre", hours(5)), nhl=nhl("pre", hours(5)))
    rig = await rig_for(espn, wanted=(KNICKS, HOU))
    await rig.after(600)
    assert set(espn.calls) == {"nba"} and espn.count("nba") == 2  # at 0 and 600 s, for both teams together
    assert rig.entity(KNICKS).attributes["team_abbr"] == "NY" and rig.entity(HOU).attributes["team_abbr"] == "HOU"


async def test_a_league_that_stops_being_wanted_stops_being_polled_and_its_snapshot_goes(rig_for) -> None:
    espn = Espn(nba=nba("pre", hours(5)))
    rig = await rig_for(espn)
    rig.wanted = set()
    rig.scores.wake()
    await settle()
    await rig.after(3600)
    assert espn.count("nba") == 1 and rig.entity() is None


async def test_leagues_are_polled_on_their_own_cadences(rig_for) -> None:
    espn = Espn(nba=nba("in", hours(-1), period=2), nhl=nhl("pre", hours(5)))
    rig = await rig_for(espn, wanted=(KNICKS, NHL_TEAM))
    await rig.after(60)
    assert (espn.count("nba"), espn.count("nhl")) == (4, 1)  # 0, 20, 40, 60 against once


# ---- cadence ------------------------------------------------------------------------------------------------------

async def test_the_cadence_goes_idle_then_soon_then_live_then_idle_again(rig_for) -> None:
    kickoff = START + LEAD + timedelta(seconds=60)  # the 15 minute mark is one minute in
    espn = Espn(nba=nba("pre", kickoff))
    rig = await rig_for(espn)
    assert espn.count("nba") == 1
    await rig.after(59)
    assert espn.count("nba") == 1  # not the 10 minute idle poll: the boundary is coming
    await rig.after(1)
    assert espn.count("nba") == 2  # at 15 minutes before the start
    await rig.after(59)
    assert espn.count("nba") == 2
    await rig.after(1)
    assert espn.count("nba") == 3  # then every minute
    espn.set("nba", nba("in", kickoff, period=1, detail="11:50 - 1st"))
    await rig.after(SOON_S)
    assert espn.count("nba") == 4 and rig.entity().state == "IN"
    await rig.after(LIVE_S - 1)
    assert espn.count("nba") == 4
    await rig.after(1)
    assert espn.count("nba") == 5  # every 20 seconds while live
    espn.set("nba", nba("post", kickoff, period=4, detail="Final"))
    await rig.after(LIVE_S)
    assert espn.count("nba") == 6 and rig.entity().state == "POST"
    await rig.after(IDLE_S - 1)
    assert espn.count("nba") == 6
    await rig.after(1)
    assert espn.count("nba") == 7  # back to the idle cadence


async def test_a_game_far_off_is_polled_every_ten_minutes(rig_for) -> None:
    espn = Espn(nba=nba("pre", hours(8)))
    rig = await rig_for(espn)
    await rig.after(3 * IDLE_S)
    assert espn.count("nba") == 4


async def test_a_start_time_that_has_passed_with_the_game_not_started_polls_every_minute(rig_for) -> None:
    espn = Espn(nba=nba("pre", hours(-0.1)))  # a delayed start
    rig = await rig_for(espn)
    await rig.after(180)
    assert espn.count("nba") == 4


async def test_a_team_going_live_after_the_league_was_idle_is_polled_fast_from_the_moment_it_is_wanted(rig_for) -> None:
    espn = Espn(nba=nba("in", hours(-1), period=2), nhl=nhl("pre", hours(5)))
    rig = await rig_for(espn, wanted=(NHL_TEAM,))
    rig.wanted = {NHL_TEAM, KNICKS}
    rig.scores.wake()
    await settle()
    assert espn.count("nba") == 1
    await rig.after(20)
    assert espn.count("nba") == 2


async def test_a_league_that_falls_due_during_another_leagues_slow_fetch_is_polled_as_soon_as_it_ends(rig_for) -> None:
    gate = asyncio.Event()
    espn = Espn(nba=nba("in", hours(-1), period=2), nhl=nhl("in", hours(-1), period=2))
    held = espn.__call__

    async def slow(league: str) -> bytes:
        if league == "nhl" and espn.count("nhl") == 1:  # the second poll, at 20 s: held while time passes
            espn.calls.append(league)
            await gate.wait()
            return espn.replies["nhl"]
        return await held(league)

    rig = await rig_for(Espn_wrap(espn, slow), wanted=(NHL_TEAM,))
    await rig.after(10)
    rig.wanted = {NHL_TEAM, KNICKS}
    rig.scores.wake()
    await settle()
    assert espn.count("nba") == 1  # fetched at 10 s, due again at 30 s
    await rig.after(10)  # NHL is due at 20 s and its fetch hangs
    await rig.after(15)  # NBA falls due at 30 s meanwhile
    gate.set()
    await settle()
    assert espn.count("nba") == 2  # polled the moment the NHL fetch ended, not at some later wake-up
    for _ in range(60):
        await rig.after(1)
        assert rig.entity() is not None  # the scorebug never flickers off


# ---- the final linger ---------------------------------------------------------------------------------------------

async def test_a_final_the_poller_watched_arrive_is_shown_for_thirty_minutes_and_listeners_hear_it_go(rig_for) -> None:
    espn = Espn(nba=nba("in", hours(-2), period=4, detail="0:30 - 4th"))
    rig = await rig_for(espn)
    assert rig.entity().attributes["show_final"] is False
    espn.set("nba", nba("post", hours(-2), period=4, detail="Final"))
    await rig.after(LIVE_S)
    assert (rig.entity().state, rig.entity().attributes["show_final"]) == ("POST", True)
    heard = rig.heard
    await rig.after(LINGER_S - 1)  # the poll that saw the final ran LIVE_S in
    assert rig.entity().attributes["show_final"] is True and rig.heard == heard
    await rig.after(1)
    assert rig.entity().attributes["show_final"] is False
    assert rig.heard == heard + 1  # the repaint that takes the scorebug away


async def test_a_game_already_final_at_the_first_poll_does_not_linger(rig_for) -> None:
    espn = Espn(nba=nba("post", hours(-4), period=4, detail="Final"))
    rig = await rig_for(espn)
    assert (rig.entity().state, rig.entity().attributes["show_final"]) == ("POST", False)


async def test_a_failed_poll_between_the_last_live_one_and_the_final_still_lingers(rig_for) -> None:
    espn = Espn(nba=nba("in", hours(-2), period=4, detail="0:30 - 4th"))
    rig = await rig_for(espn)
    espn.set("nba", SportsFetchFailed("HTTP 503"))
    await rig.after(LIVE_S)
    espn.set("nba", nba("post", hours(-2), period=4, detail="Final"))
    await rig.after(LIVE_S)
    assert rig.entity().attributes["show_final"] is True


async def test_losing_interest_in_a_league_forgets_what_it_had_seen_live(rig_for) -> None:
    espn = Espn(nba=nba("in", hours(-2), period=4))
    rig = await rig_for(espn)
    rig.wanted = set()
    rig.scores.wake()
    await settle()
    espn.set("nba", nba("post", hours(-2), period=4, detail="Final"))
    rig.wanted = {KNICKS}
    rig.scores.wake()
    await settle()
    assert rig.entity().attributes["show_final"] is False  # a restart of interest, like a restart of the process


# ---- failure and staleness ----------------------------------------------------------------------------------------

async def test_the_last_snapshot_serves_until_it_is_three_poll_intervals_old_then_the_entity_goes(rig_for) -> None:
    espn = Espn(nba=nba("in", hours(-1), period=2, detail="5:00 - 2nd"))
    rig = await rig_for(espn)
    espn.set("nba", SportsFetchFailed("HTTP 503"))
    await rig.after(STALE_AFTER_POLLS * LIVE_S)
    assert rig.entity() is not None
    await rig.after(1)
    assert rig.entity() is None


async def test_staleness_is_judged_by_the_cadence_the_good_poll_ran_at(rig_for) -> None:
    espn = Espn(nba=nba("pre", hours(8)))
    rig = await rig_for(espn)
    espn.set("nba", SportsFetchFailed("HTTP 503"))
    await rig.after(STALE_AFTER_POLLS * IDLE_S)
    assert rig.entity() is not None
    await rig.after(1)
    assert rig.entity() is None


async def test_listeners_hear_the_entity_go_stale_and_come_back(rig_for) -> None:
    espn = Espn(nba=nba("in", hours(-1), period=2))
    rig = await rig_for(espn)
    espn.set("nba", SportsFetchFailed("HTTP 503"))
    heard = rig.heard
    await rig.after(STALE_AFTER_POLLS * LIVE_S + 1)
    assert rig.entity() is None and rig.heard > heard
    heard = rig.heard
    espn.set("nba", nba("in", hours(-1), period=3))
    await rig.after(LIVE_S)
    assert rig.entity().attributes["quarter"] == 3 and rig.heard == heard + 1


async def test_a_failure_is_logged_once_per_streak_without_a_url(rig_for, caplog) -> None:
    espn = Espn(nba=SportsFetchFailed("HTTP 503"))
    with caplog.at_level(logging.INFO, logger="director.sports.poller"):
        rig = await rig_for(espn)
        await rig.after(10 * SOON_S)
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1 and "HTTP 503" in warnings[0].getMessage() and "nba" in warnings[0].getMessage()
        assert "http://" not in caplog.text and "https://" not in caplog.text and "espn.com" not in caplog.text
        espn.set("nba", nba("pre", hours(8)))
        await rig.after(SOON_S)
        espn.set("nba", SportsFetchFailed("HTTP 500"))
        await rig.after(IDLE_S)
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 2  # a new streak logs again


async def test_a_body_that_is_not_a_scoreboard_is_a_failure_that_keeps_the_last_snapshot(rig_for) -> None:
    espn = Espn(nba=nba("pre", hours(8)))
    rig = await rig_for(espn)
    espn.set("nba", b"<html>maintenance</html>")
    await rig.after(IDLE_S)
    assert rig.entity().state == "PRE"


async def test_a_team_not_on_todays_scoreboard_is_not_found_and_is_not_a_failure(rig_for, caplog) -> None:
    espn = Espn(nba=nba("pre", hours(8)))
    with caplog.at_level(logging.WARNING, logger="director.sports.poller"):
        rig = await rig_for(espn, wanted=("sports.nba_1",))
        await rig.after(IDLE_S)
    assert rig.entity("sports.nba_1").state == "NOT_FOUND" and caplog.records == []


# ---- the entity and its listeners ---------------------------------------------------------------------------------

async def test_only_valid_team_ids_have_an_entity(rig_for) -> None:
    rig = await rig_for(Espn(nba=nba("pre", hours(8))))
    assert rig.entity("sports.nba_0") is None and rig.entity("weather.rain") is None
    assert rig.entity("sports.nhl_18") is None  # a league that was never polled


async def test_listeners_hear_a_changed_score_but_not_an_identical_poll(rig_for) -> None:
    espn = Espn(nba=nba("in", hours(-1), period=2, detail="5:00 - 2nd", scores=("50", "48")))
    rig = await rig_for(espn)
    heard = rig.heard
    assert heard >= 1
    await rig.after(LIVE_S)
    assert rig.heard == heard  # the same game again
    espn.set("nba", nba("in", hours(-1), period=2, detail="4:40 - 2nd", scores=("52", "48")))
    await rig.after(LIVE_S)
    assert rig.heard == heard + 1


async def test_a_broken_listener_does_not_stop_the_poller(rig_for) -> None:
    espn = Espn(nba=nba("in", hours(-1), period=2))
    rig = await rig_for(espn)

    def boom() -> None:
        raise RuntimeError("listener")

    rig.scores.add_listener(boom)
    espn.set("nba", nba("in", hours(-1), period=3))
    await rig.after(LIVE_S)
    assert rig.entity().attributes["quarter"] == 3


async def test_a_removed_listener_is_not_called(rig_for) -> None:
    espn = Espn(nba=nba("in", hours(-1), period=2))
    rig = await rig_for(espn)
    calls: list[int] = []
    remove = rig.scores.add_listener(lambda: calls.append(1))
    remove()
    espn.set("nba", nba("in", hours(-1), period=3))
    await rig.after(LIVE_S)
    assert calls == []


# ---- what wants a league ------------------------------------------------------------------------------------------

def activity(entity: str, enabled: bool = True, when: str | None = None) -> SimpleNamespace:
    """What `wanted_sports` reads of an Activity: whether it is enabled and every entity it reads."""
    return SimpleNamespace(enabled=enabled, entities=(entity, *(() if when is None else (when,))))


def sports_rule(team: str, enabled: bool = True) -> SimpleNamespace:
    """What `wanted_sports` reads of a Rule: whether it is enabled and its trigger."""
    return SimpleNamespace(enabled=enabled, trigger=SportsTrigger(type="sports", team=team))


class Settings:
    def __init__(self, *activities: SimpleNamespace, rules: tuple[SimpleNamespace, ...] = ()) -> None:
        self.activities = activities
        self.rules = rules


def test_only_enabled_activities_with_a_valid_sports_id_want_a_team() -> None:
    settings = Settings(activity(KNICKS), activity(HOU, enabled=False), activity("sensor.game"),
                        activity("sports.nba_abc"), activity("sports.nhl_10"))
    assert wanted_sports(settings) == frozenset({KNICKS, "sports.nhl_10"})


def test_an_activity_gated_on_a_sports_entity_wants_that_team_too() -> None:
    settings = Settings(activity("sensor.game", when=HOU))
    assert wanted_sports(settings) == frozenset({HOU})


def test_an_enabled_rule_with_a_sports_trigger_wants_its_team() -> None:
    assert wanted_sports(Settings(rules=(sports_rule(HOU),))) == frozenset({HOU})


def test_a_disabled_rule_does_not_want_its_team() -> None:
    assert wanted_sports(Settings(rules=(sports_rule(HOU, enabled=False),))) == frozenset()


def test_other_triggers_want_no_team() -> None:
    ha = SimpleNamespace(enabled=True, trigger=HaStateTrigger(type="ha_state", entity_id="sensor.game",
                                                              match={"equals": "on"}))
    assert wanted_sports(Settings(rules=(ha,))) == frozenset()


async def test_a_league_only_a_rule_wants_is_polled_and_a_team_both_want_costs_one_request(rig_for) -> None:
    espn = Espn(nba=nba("in", START, period=2))
    settings = Settings(activity(KNICKS), rules=(sports_rule(KNICKS), sports_rule(HOU)))
    rig = await rig_for(espn, wanted=wanted_sports(settings))
    assert rig.wanted == {KNICKS, HOU} and espn.count("nba") == 1
    assert rig.entity(HOU).state == "IN"
    rig.wanted = set(wanted_sports(Settings(rules=(sports_rule(HOU),))))  # the activity goes; the rule still wants nba
    rig.scores.wake()
    await rig.after(LIVE_S)
    assert espn.count("nba") == 2
