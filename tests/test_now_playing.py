"""The Now Playing service: one link per paired Apple TV, reconnect backoff, polls, artwork and apps."""

from __future__ import annotations

import asyncio
import io
from datetime import datetime, timezone

import pytest
from PIL import Image
from pyatv import exceptions as pyatv_exc

from director.apple_tv_pyatv import PyatvAppleTvs, Unreachable
from director.apple_tv_store import AppleTv, AppleTvCreds, AppleTvStore
from director.config import Credentials
from director.now_playing import (
    CHECK_FAILURES_MAX,
    CHECK_TIMEOUT_S,
    MAX_ARTWORK_BYTES,
    POLL_S,
    SETTLE_S,
    STALE_CHECK_S,
    NotPaired,
    NowPlayingService,
    decode_artwork,
)
from tests.fakes import FakeAtvConfig, FakeClock, FakePlaying, FakePyatv, settle

START = datetime(2026, 12, 7, 21, tzinfo=timezone.utc)
LIVING = FakeAtvConfig("Living Room", "192.0.2.40", identifier="ATV-LIVING")
BEDROOM = FakeAtvConfig("Bedroom", "192.0.2.41", identifier="ATV-BEDROOM")
TV = FakePlaying("Playing", title="Woe’s Hollow", series="Severance", season=2, episode=4, position=1394,
                 total_time=2462, hash="art-1")


def png(size=(64, 36), color=(200, 40, 40)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


def entry(id="living-room", name="Living Room", ip="192.0.2.40", ident="ATV-LIVING", companion=True) -> AppleTv:
    return AppleTv.model_validate({"id": id, "name": name, "model": "Apple TV 4K", "identifiers": [ident],
                                   "address": ip, "paired": {"airplay": True, "companion": companion}})


class Rig:
    def __init__(self, tmp_path, devices=(LIVING,), entries=None) -> None:
        self.clock = FakeClock(START)
        self.fake = FakePyatv(list(devices))
        self.store = AppleTvStore(tmp_path)
        for e in entries if entries is not None else [entry()]:
            self.store.save_device(e, AppleTvCreds(Credentials("AIR"), Credentials("COMP")))
        self.connect_times: list[float] = []
        real = self.fake.connect

        async def timed(config, loop, **kw):
            self.connect_times.append(self.clock.monotonic())
            return await real(config, loop, **kw)

        boundary = PyatvAppleTvs(scan=self.fake.scan, pair=self.fake.pair, connect=timed, environ={}, timeout=1)
        self.wakes = 0
        self.renders: list[str] = []
        self.seen_apps: list[str] = []
        self.service = NowPlayingService(self.store, boundary, self.clock, self._wake, on_app=self.seen_apps.append)
        self.service.add_listener(self.renders.append)

    def _wake(self) -> None:
        self.wakes += 1

    async def __aenter__(self) -> "Rig":
        self.service.start()
        await settle()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.service.close()

    def state(self, device_id="living-room"):
        return self.service.snapshot()[device_id]


async def test_connects_each_device_and_reads_what_is_playing(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.fake.playing = TV
        await rig.clock.advance(15)
        state = rig.state()
        assert (state.status, state.play_state, state.title, state.app_name) == (
            "connected", "playing", "Woe’s Hollow", "TV")


async def test_backoff_doubles_to_sixty_and_resets_after_a_successful_connect(tmp_path):
    rig = Rig(tmp_path)
    rig.fake.connect_script = [OSError(113, "No route")] * 8
    async with rig:
        await rig.clock.advance(200)
        assert rig.connect_times == [0, 1, 3, 7, 15, 31, 63, 123, 183]
        assert rig.state().status == "connected"
        rig.fake.connect_script = [OSError(113, "No route")] * 2
        rig.fake.link.lose()
        await settle()
        assert rig.state().status == "connecting" and rig.state().play_state == "unknown"
        await rig.clock.advance(10)
        assert rig.connect_times[9:] == [201, 203, 207]  # lost at 200: 1 s, then doubling again


async def test_retry_in_counts_down_to_the_next_attempt(tmp_path):
    rig = Rig(tmp_path)
    rig.fake.connect_script = [OSError(113, "No route")] * 6
    async with rig:
        await rig.clock.advance(16)  # attempts at 0, 1, 3, 7, 15; the next is at 31
        assert rig.service.retry_in("living-room") == 15
        assert rig.service.retry_in("nobody") is None


async def test_polls_every_fifteen_seconds(tmp_path):
    async with Rig(tmp_path) as rig:
        polls = []
        original = rig.fake.link.metadata.playing

        async def counted():
            polls.append(rig.clock.monotonic())
            return await original()

        rig.fake.link.metadata.playing = counted
        await rig.clock.advance(46)
        assert polls == [15, 30, 45]


async def test_push_updates_apply_between_polls(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.fake.link.push(FakePlaying("Paused", title="Glass Horizon", artist="The Quiet Hours", album="Low Tide",
                                       position=102, total_time=231))
        assert rig.state().play_state == "paused" and rig.state().artist == "The Quiet Hours"


async def test_on_change_fires_only_on_play_state_app_or_status_changes(tmp_path):
    async with Rig(tmp_path) as rig:
        connected = rig.wakes
        link = rig.fake.link
        link.push(TV)
        assert rig.wakes == connected + 1
        link.push(FakePlaying("Playing", title="Woe’s Hollow", series="Severance", season=2, episode=4,
                              position=1400, total_time=2462, hash="art-1"))
        link.push(FakePlaying("Playing", title="Another title", series="Severance", season=2, episode=5,
                              position=10, total_time=2462, hash="art-2"))
        assert rig.wakes == connected + 1
        assert rig.renders.count("living-room") >= 3
        rig.fake.app = ("com.netflix.Netflix", "Netflix")
        link.push()
        assert rig.wakes == connected + 2


async def test_artwork_is_fetched_once_per_hash_and_kept(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.fake.artwork_bytes = png()
        rig.fake.link.push(TV)
        await settle()
        assert rig.fake.artwork_calls == 1
        art = rig.service.artwork("living-room")
        assert art is not None and art.size == (64, 36)
        for _ in range(3):
            rig.fake.link.push(TV)
            await rig.clock.advance(15)
        assert rig.fake.artwork_calls == 1
        rig.fake.link.push(FakePlaying("Playing", title="Next", position=1, total_time=10, hash="art-2"))
        await settle()
        assert rig.fake.artwork_calls == 2


async def test_no_artwork_for_a_hash_is_not_asked_again(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.fake.artwork_bytes = None
        rig.fake.link.push(TV)
        await rig.clock.advance(45)
        assert rig.fake.artwork_calls == 1 and rig.service.artwork("living-room") is None


@pytest.mark.parametrize("body", [b"not an image", b"\x00" * (MAX_ARTWORK_BYTES + 1)], ids=["garbage", "oversized"])
async def test_oversized_or_undecodable_artwork_is_dropped(tmp_path, body):
    async with Rig(tmp_path) as rig:
        rig.fake.artwork_bytes = body
        rig.fake.link.push(TV)
        await settle()
        assert rig.service.artwork("living-room") is None
        assert rig.state().status == "connected"


async def test_huge_artwork_is_shrunk_to_the_card(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.fake.artwork_bytes = png((3000, 3000))
        rig.fake.link.push(TV)
        await settle()
        assert max(rig.service.artwork("living-room").size) <= 1088


async def test_auth_failure_stops_retrying_until_reconcile(tmp_path):
    rig = Rig(tmp_path)
    rig.fake.connect_script = [pyatv_exc.AuthenticationError("bad")]
    async with rig:
        assert rig.state().status == "needs_repair"
        await rig.clock.advance(600)
        assert len(rig.connect_times) == 1 and rig.service.retry_in("living-room") is None
        rig.service.reconcile()
        await settle()
        assert len(rig.connect_times) == 2 and rig.state().status == "connected"


async def test_missing_credentials_need_a_repair(tmp_path):
    rig = Rig(tmp_path)
    (tmp_path / "apple-tv-creds" / "living-room.json").unlink()
    async with rig:
        assert rig.state().status == "needs_repair" and rig.connect_times == []


async def test_a_poll_rejected_for_credentials_needs_a_repair(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.fake.poll_error = pyatv_exc.AuthenticationError("expired")
        await rig.clock.advance(15)
        assert rig.state().status == "needs_repair" and rig.fake.link.closed


async def test_a_poll_that_fails_reconnects(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.fake.poll_error = pyatv_exc.ConnectionLostError("gone")
        await rig.clock.advance(15)
        assert rig.fake.links[0].closed
        rig.fake.poll_error = None
        await rig.clock.advance(1)
        assert len(rig.connect_times) == 2 and rig.state().status == "connected"


async def test_a_hung_poll_counts_as_a_lost_link(tmp_path):
    async with Rig(tmp_path) as rig:
        hang = asyncio.get_running_loop().create_future()
        rig.fake.link.metadata.playing = lambda: hang
        await rig.clock.advance(15 + 10)
        assert rig.fake.links[0].closed and rig.state().status in ("connecting", "connected")
        await rig.clock.advance(1)
        assert len(rig.connect_times) == 2


async def test_removing_a_device_closes_its_link_and_drops_its_state(tmp_path):
    entries = [entry(), entry("bedroom", "Bedroom", "192.0.2.41", "ATV-BEDROOM")]
    async with Rig(tmp_path, devices=(LIVING, BEDROOM), entries=entries) as rig:
        assert set(rig.service.snapshot()) == {"living-room", "bedroom"}
        living = rig.fake.links[0]
        rig.store.remove("living-room")
        rig.service.reconcile()
        await settle()
        assert living.closed and set(rig.service.snapshot()) == {"bedroom"}
        assert not rig.fake.links[1].closed


async def test_adding_a_device_starts_its_link(tmp_path):
    async with Rig(tmp_path, devices=(LIVING, BEDROOM)) as rig:
        rig.store.save_device(entry("bedroom", "Bedroom", "192.0.2.41", "ATV-BEDROOM"),
                              AppleTvCreds(Credentials("AIR")))
        rig.service.reconcile()
        await settle()
        assert rig.service.snapshot()["bedroom"].status == "connected"


async def test_reconcile_with_restart_reconnects_with_new_credentials(tmp_path):
    async with Rig(tmp_path) as rig:
        first = rig.fake.links[0]
        rig.service.reconcile(restart=frozenset({"living-room"}))
        await settle()
        assert first.closed and len(rig.fake.links) == 2


async def test_the_app_list_loads_once_after_connect_and_refresh_is_single_flight(tmp_path):
    async with Rig(tmp_path) as rig:
        assert rig.service.apps("living-room") == [("com.apple.TVWatchList", "TV"), ("com.netflix.Netflix", "Netflix")]
        assert rig.fake.app_list_calls == 1
        rig.fake.app_list = [("com.disney.disneyplus", "Disney+")]
        first, second = await asyncio.gather(rig.service.refresh_apps("living-room"),
                                             rig.service.refresh_apps("living-room"))
        assert first == second == [("com.disney.disneyplus", "Disney+")] and rig.fake.app_list_calls == 2


async def test_the_app_list_names_the_current_app(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.fake.app_list = [("com.apple.TVWatchList", "Apple TV")]
        await rig.service.refresh_apps("living-room")
        rig.fake.link.push(TV)
        assert rig.state().app_name == "Apple TV"


async def test_apps_without_companion_are_not_paired(tmp_path):
    async with Rig(tmp_path, entries=[entry(companion=False)]) as rig:
        assert rig.service.apps("living-room") is None and rig.fake.app_list_calls == 0
        with pytest.raises(NotPaired):
            await rig.service.refresh_apps("living-room")


async def test_refreshing_apps_while_disconnected_is_unreachable(tmp_path):
    rig = Rig(tmp_path)
    rig.fake.connect_script = [OSError(113, "No route")] * 3
    async with rig:
        with pytest.raises(Unreachable):
            await rig.service.refresh_apps("living-room")


async def test_apps_seen_playing_are_remembered_most_recent_first(tmp_path):
    async with Rig(tmp_path) as rig:
        rig.fake.link.push(TV)
        rig.fake.app = ("com.example.player", "Example Player")
        rig.fake.link.push()
        recent = AppleTvStore(tmp_path).library.get("living-room").recent_apps
        assert [a.bundle_id for a in recent] == ["com.example.player", "com.apple.TVWatchList"]
        assert rig.seen_apps == ["com.apple.TVWatchList", "com.example.player"]  # the icon prefetch hook


async def test_close_leaves_no_pending_tasks_and_closes_every_link(tmp_path):
    rig = Rig(tmp_path)
    rig.fake.connect_script = [OSError(113, "No route")]
    async with rig:
        await rig.clock.advance(1)
        rig.fake.link.push(TV)
    await settle()
    assert all(link.closed for link in rig.fake.links)
    assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task()] == []


async def test_a_stale_links_late_push_is_ignored(tmp_path):
    async with Rig(tmp_path) as rig:
        old = rig.fake.links[0]
        rig.service.reconcile(restart=frozenset({"living-room"}))
        await settle()
        rig.fake.playing = TV
        old.push_updater.listener.playstatus_update(None, FakePlaying("Paused", title="Stale"))
        assert rig.state().title != "Stale"


async def test_name_is_the_library_name_and_none_once_removed(tmp_path):
    async with Rig(tmp_path) as rig:
        living = rig.store.library.get("living-room")
        assert rig.service.name("living-room") == living.name
        rig.store.remove("living-room")
        assert rig.service.name("living-room") is None


@pytest.mark.parametrize("fmt", ["BMP", "TIFF", "ICO"])
def test_artwork_in_a_format_outside_the_web_allowlist_is_refused(fmt):
    out = io.BytesIO()
    Image.new("RGB", (64, 64), "red").save(out, fmt)
    assert decode_artwork(out.getvalue()) is None


def test_artwork_over_pillows_bomb_threshold_is_refused_before_decoding(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    assert decode_artwork(png((40, 30))) is None


# ---- a link that stays up but stops reporting ------------------------------------------------------


def cached(link, playing=TV) -> None:
    """The link keeps answering polls from what it heard last, whatever the Apple TV does now."""

    async def answer():
        return playing

    link.metadata.playing = answer


async def playing_then_silent(rig) -> object:
    """TV is pushed once, then the first link never pushes again."""
    link = rig.fake.link
    link.push(TV)
    cached(link)
    await settle()
    return link


async def test_a_silent_playing_link_is_replaced_and_a_turned_off_apple_tv_reads_idle(tmp_path):
    async with Rig(tmp_path) as rig:
        old = await playing_then_silent(rig)
        rig.fake.playing = FakePlaying("Idle")
        wakes = rig.wakes
        await rig.clock.advance(STALE_CHECK_S - 1)
        assert len(rig.connect_times) == 1
        await rig.clock.advance(2)
        # still settling: an early "idle" is not an answer
        assert rig.state().play_state == "playing" and not old.closed
        await rig.clock.advance(SETTLE_S)
        assert (rig.state().status, rig.state().play_state) == ("connected", "idle")
        assert rig.wakes == wakes + 1 and old.closed and not rig.fake.link.closed
        await rig.clock.advance(3 * STALE_CHECK_S)
        assert len(rig.connect_times) == 2  # idle devices are left alone


async def test_a_show_still_playing_moves_to_the_fresh_link_unnoticed(tmp_path):
    async with Rig(tmp_path) as rig:
        old = await playing_then_silent(rig)
        wakes, seen = rig.wakes, []
        rig.service.add_listener(lambda _: seen.append((rig.state().status, rig.state().play_state, rig.state().title)))
        await rig.clock.advance(STALE_CHECK_S + SETTLE_S)
        fresh = rig.fake.link
        assert fresh is not old and old.closed and not fresh.closed
        assert rig.wakes == wakes and set(seen) <= {("connected", "playing", TV.title)}
        old.push_updater.listener.playstatus_update(None, FakePlaying("Paused", title="Late"))
        old.listener.connection_lost(ConnectionResetError("late"))
        await settle()
        assert rig.state().play_state == "playing" and rig.state().status == "connected"
        fresh.push(FakePlaying("Paused", title="Heard"))
        assert rig.state().title == "Heard"


async def test_the_check_repeats_after_another_quiet_spell(tmp_path):
    async with Rig(tmp_path) as rig:
        await playing_then_silent(rig)
        await rig.clock.advance(2 * (STALE_CHECK_S + POLL_S + SETTLE_S))
        assert len(rig.connect_times) == 3


async def test_an_idle_reading_that_turns_into_playing_while_settling_is_never_shown(tmp_path):
    async with Rig(tmp_path) as rig:
        await playing_then_silent(rig)
        rig.fake.playing = FakePlaying("Idle")
        wakes = rig.wakes
        await rig.clock.advance(STALE_CHECK_S + 1)
        rig.fake.link.push(TV)
        await rig.clock.advance(SETTLE_S)
        assert rig.state().play_state == "playing" and rig.wakes == wakes


async def test_pushes_keep_the_check_from_running(tmp_path):
    async with Rig(tmp_path) as rig:
        for _ in range(4):
            rig.fake.link.push(TV)
            await rig.clock.advance(STALE_CHECK_S - POLL_S)
        assert len(rig.connect_times) == 1


async def test_a_push_on_the_old_link_abandons_the_check(tmp_path):
    async with Rig(tmp_path) as rig:
        old = await playing_then_silent(rig)
        rig.fake.playing = FakePlaying("Idle")
        await rig.clock.advance(STALE_CHECK_S + 1)
        old.push(TV)
        await settle()
        assert rig.fake.links[1].closed and not old.closed and rig.state().play_state == "playing"


@pytest.mark.parametrize("state", ["Paused", "Idle", "Stopped"])
async def test_a_device_that_keeps_no_rule_matching_is_never_checked(tmp_path, state):
    async with Rig(tmp_path) as rig:
        rig.fake.link.push(FakePlaying(state))
        await rig.clock.advance(3 * STALE_CHECK_S)
        assert len(rig.connect_times) == 1


FAILURES = [OSError(113, "No route"), RuntimeError("refused"), pyatv_exc.AuthenticationError("expired")]


@pytest.mark.parametrize("error", FAILURES, ids=["unreachable", "refused", "rejected"])
async def test_one_failed_check_leaves_a_show_alone_and_is_retried(tmp_path, error):
    async with Rig(tmp_path) as rig:
        old = await playing_then_silent(rig)
        rig.fake.connect_script = [error]
        wakes = rig.wakes
        await rig.clock.advance(STALE_CHECK_S)
        assert (rig.state().status, rig.state().play_state) == ("connected", "playing")
        assert rig.wakes == wakes and not old.closed
        await rig.clock.advance(POLL_S + SETTLE_S)
        assert len(rig.connect_times) == 3 and old.closed and rig.wakes == wakes


@pytest.mark.parametrize("error", FAILURES, ids=["unreachable", "refused", "rejected"])
async def test_repeated_failed_checks_drop_the_link_and_reconnect(tmp_path, error):
    async with Rig(tmp_path) as rig:
        old = await playing_then_silent(rig)
        rig.fake.connect_script = [error] * CHECK_FAILURES_MAX
        await rig.clock.advance(STALE_CHECK_S + (CHECK_FAILURES_MAX - 1) * POLL_S)
        assert (rig.state().status, rig.state().play_state) == ("connecting", "unknown") and old.closed
        await rig.clock.advance(1)
        assert rig.state().status == "connected"  # the normal reconnect decides what is wrong


async def test_a_push_resets_the_count_of_failed_checks(tmp_path):
    async with Rig(tmp_path) as rig:
        old = await playing_then_silent(rig)
        for _ in range(2):
            rig.fake.connect_script = [OSError(113, "No route")] * (CHECK_FAILURES_MAX - 1)
            await rig.clock.advance(STALE_CHECK_S + (CHECK_FAILURES_MAX - 2) * POLL_S)
            old.push(TV)
        assert rig.state().status == "connected" and not old.closed
        assert len(rig.connect_times) == 1 + 2 * (CHECK_FAILURES_MAX - 1)


def held_connects(rig) -> tuple[asyncio.Event, list]:
    """Connects from now on wait for the returned event; the list counts them."""
    gate, calls, real = asyncio.Event(), [], rig.service._boundary.connect

    async def connect(device, creds):
        calls.append(device.id)
        await gate.wait()
        return await real(device, creds)

    rig.service._boundary.connect = connect
    return gate, calls


async def test_a_hung_check_is_bounded_and_never_piles_up_connects(tmp_path):
    async with Rig(tmp_path) as rig:
        old = await playing_then_silent(rig)
        _, calls = held_connects(rig)
        await rig.clock.advance(STALE_CHECK_S + CHECK_TIMEOUT_S)
        assert rig.state().status == "connected" and not old.closed
        await rig.clock.advance(CHECK_FAILURES_MAX * POLL_S)
        assert old.closed and len(calls) == 2  # the one check, then the ordinary reconnect


@pytest.mark.parametrize("why", ["push", "timeout", "stop"])
async def test_a_connect_nobody_waits_for_any_more_finishes_and_is_closed(tmp_path, why):
    async with Rig(tmp_path) as rig:
        old = await playing_then_silent(rig)
        gate, _ = held_connects(rig)
        await rig.clock.advance(STALE_CHECK_S + 1)
        if why == "push":
            old.push(TV)
        elif why == "timeout":
            await rig.clock.advance(CHECK_TIMEOUT_S)
        else:
            rig.store.remove("living-room")
            rig.service.reconcile()
        await settle()
        gate.set()
        await settle()
        assert len(rig.fake.links) == 2 and rig.fake.links[1].closed


async def test_closing_the_service_cancels_a_connect_in_flight(tmp_path):
    async with Rig(tmp_path) as rig:
        await playing_then_silent(rig)
        held_connects(rig)
        await rig.clock.advance(STALE_CHECK_S + 1)
    assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task()] == []


async def settling_from(rig, early: FakePlaying) -> list:
    """A check whose fresh link reads `early` first, then TV. Returns what was shown meanwhile."""
    await playing_then_silent(rig)
    seen: list = []
    rig.service.add_listener(lambda _: seen.append((rig.state().play_state, rig.state().title,
                                                    rig.state().artwork_hash)))
    rig.fake.playing = early
    await rig.clock.advance(STALE_CHECK_S + 2)
    rig.fake.link.push(TV)
    await rig.clock.advance(SETTLE_S)
    return seen


@pytest.mark.parametrize("early", [
    FakePlaying("Paused", title=TV.title, position=1394, total_time=2462, hash="art-1"),
    FakePlaying("Playing"),
    FakePlaying("Playing", hash="art-1"),
    FakePlaying("Playing", title=TV.title),
], ids=["paused-first", "state-before-metadata", "no-title", "no-artwork"])
async def test_a_half_heard_reading_is_never_shown(tmp_path, early):
    async with Rig(tmp_path) as rig:
        wakes = rig.wakes + 1  # the first TV push
        seen = await settling_from(rig, early)
        assert rig.wakes == wakes and set(seen) <= {("playing", TV.title, "art-1")}
        assert rig.fake.links[0].closed


@pytest.mark.parametrize("stop", ["close", "restart", "remove", "lost"])
async def test_stopping_during_a_check_closes_both_links(tmp_path, stop):
    async with Rig(tmp_path) as rig:
        old = await playing_then_silent(rig)
        rig.fake.playing = FakePlaying("Idle")
        await rig.clock.advance(STALE_CHECK_S + 1)
        fresh = rig.fake.link
        assert fresh is not old and not fresh.closed
        if stop == "close":
            await rig.service.close()
        elif stop == "restart":
            rig.service.reconcile(restart=frozenset({"living-room"}))
        elif stop == "remove":
            rig.store.remove("living-room")
            rig.service.reconcile()
        else:
            old.lose()
        await settle()
        assert old.closed and fresh.closed
    assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task()] == []


# ---- partial scan records ------------------------------------------------------------------------


@pytest.mark.parametrize("partial", [LIVING.with_services("raop"), LIVING.with_services("companion"),
                                     LIVING.with_services("airplay", "raop", tunnel=False)])
async def test_a_stale_check_that_gets_a_partial_record_keeps_the_link_and_playing(tmp_path, partial):
    async with Rig(tmp_path) as rig:
        rig.fake.playing = TV
        await rig.clock.advance(POLL_S)
        old, scans = rig.fake.link, len(rig.fake.scans)
        rig.fake.devices = [partial]
        await rig.clock.advance(STALE_CHECK_S + SETTLE_S)
        assert len(rig.fake.scans) > scans  # it did check
        assert not old.closed and all(link.closed for link in rig.fake.links if link is not old)
        assert (rig.state().status, rig.state().play_state) == ("connected", "playing")


async def test_a_first_connect_on_a_partial_record_retries_until_it_is_whole(tmp_path):
    rig = Rig(tmp_path, devices=(LIVING.with_services("raop"),))
    rig.fake.playing = TV
    async with rig:
        assert rig.state().status == "connecting" and not rig.fake.links
        rig.fake.devices = [LIVING]
        await rig.clock.advance(1)
        assert (rig.state().status, rig.state().play_state) == ("connected", "playing")


# ---- an unexpected error in a device's task -------------------------------------------------------


async def test_an_unexpected_error_drops_the_link_and_reconnects(tmp_path, caplog):
    async with Rig(tmp_path) as rig:
        rig.fake.playing = TV
        await rig.clock.advance(POLL_S)
        first = rig.fake.link

        async def broken():
            return object()  # nothing sample_of can read

        first.metadata.playing = broken
        await rig.clock.advance(POLL_S)
        assert first.closed
        assert (rig.state().status, rig.state().play_state) == ("connecting", "unknown")
        assert rig.service.retry_in("living-room") == 1
        assert "AttributeError" in caplog.text
        await rig.clock.advance(1)
        assert rig.fake.link is not first
        assert (rig.state().status, rig.state().play_state) == ("connected", "playing")


async def test_an_error_that_keeps_coming_back_is_retried_ever_more_slowly(tmp_path):
    rig = Rig(tmp_path)
    rig.fake.playing = object()
    async with rig:
        await rig.clock.advance(200)
        assert rig.connect_times == [0, 1, 3, 7, 15, 31, 63, 123, 183]
        assert all(link.closed for link in rig.fake.links)
        rig.fake.playing = TV
        await rig.clock.advance(60)
        assert rig.state().play_state == "playing"
        rig.fake.link.lose()  # an ordinary loss afterwards is back to the short delay
        await settle()
        assert rig.service.retry_in("living-room") == 1


async def test_a_failing_change_callback_does_not_end_the_device_task(tmp_path):
    rig = Rig(tmp_path)
    broken = [True]

    def on_change() -> None:
        if broken:
            raise RuntimeError("runner")

    rig.service._on_change = on_change
    async with rig:
        await rig.clock.advance(5)
        broken.clear()
        rig.fake.playing = TV
        await rig.clock.advance(120)
        assert (rig.state().status, rig.state().play_state) == ("connected", "playing")
