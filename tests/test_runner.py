"""Runner: evaluator + machine + side effects, driven by a fake clock, fake sun and fake HA."""

import asyncio
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from types import MappingProxyType

from director.config import RetryConfig
from director.ha import EntityData
from director.end_reason import EndReason
from director.evaluator import Suppression
from director.remuxer import CardParams, CompositeParams, HoldParams, RemuxStartFailed
from director.rules import Card, CardField, CardSource, NowPlaying, NowPlayingSource, Rule, StreamSource
from director.runner import NoSource, Runner, UnknownSource
from director.sender import CredentialsRejected, DeviceUnreachable, NotPlaying, ReceiverBusy
from director.settings import EffectiveSettings
from director.weather_rules import WeatherReaders
from director.state_store import Persisted, StateStore
from tests.fakes import FakeClock, FakeRemuxerFactory, FakeSender, FakeSettings, FakeSplicer, FakeSun, settle

NY = ZoneInfo("America/New_York")
DEN = ZoneInfo("America/Denver")
FRI = date(2026, 12, 4)
SAT = FRI + timedelta(days=1)
NOISE = "binary_sensor.noise"
BELL = "event.doorbell"
RETRY = RetryConfig(count=3, delays_s=(15, 60, 180))
FAKE_MAX_SLEEP_S = 3 * 24 * 3600
HARBOR = StreamSource(id="camera", name="Camera", url="https://cam.example/x.m3u8")
HARBOR_PARAMS = CompositeParams("camera", HARBOR.url, None, None, panel=False)
SKY = StreamSource(id="sky", name="Sky", url="rtsp://sky.lan/x")


def at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm), tzinfo=NY)


GOLDEN_START, GOLDEN_END = at(FRI, 18, 15), at(FRI, 19, 15)  # sunset 19:00, -45/+15


def rule(id, trigger, source_id="camera", **kw) -> Rule:
    return Rule.model_validate({"id": id, "name": id.title(), "enabled": True, "source_id": source_id,
                                "trigger": trigger, "active_hours": None, **kw})


GOLDEN = rule("golden-hour", {"type": "sun", "event": "sunset", "start_offset_min": -45, "end_offset_min": 15})
SCHED = rule("sched", {"type": "schedule", "days": ["fri"], "start": "18:30", "end": "19:00"}, source_id="sky")
NOISY = rule("noise", {"type": "ha_state", "entity_id": NOISE, "match": {"equals": "on"}, "hold_after_min": 5},
             source_id="sky")


def settings(*rules, enabled=True, retry=RETRY) -> EffectiveSettings:
    return EffectiveSettings(enabled=enabled, retry=retry, sources=(HARBOR, SKY), rules=rules or (GOLDEN,))


class FakeHaStates:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.entities: dict[str, EntityData] = {}  # full state + attributes, for the timestamps rules read
        self.connected = True
        self.on_change = lambda: None

    @property
    def status(self) -> str:
        return "connected" if self.connected else "disconnected"

    def states(self):
        return dict(self.values) if self.connected else {}

    def set(self, entity_id: str, value: str) -> None:
        self.values[entity_id] = value
        self.on_change()

    def entity(self, entity_id: str) -> EntityData | None:
        return self.entities.get(entity_id)


class FakeNowPlaying:
    """The Now Playing service's snapshot: one NpState per Apple TV; `set` wakes the runner."""

    def __init__(self) -> None:
        self.devices: dict = {}
        self.on_change = lambda: None

    def snapshot(self):
        return dict(self.devices)

    def set(self, device_id: str, state) -> None:
        self.devices[device_id] = state
        self.on_change()




class FakeWeather:
    """The built-in weather sources' entities; `set_alerts` wakes the runner like a poller announce does."""

    def __init__(self) -> None:
        self.alerts = None
        self.rain = None
        self.covered = None
        self.on_change = lambda: None

    def readers(self) -> WeatherReaders:
        return WeatherReaders(lambda: self.alerts, lambda: self.rain, lambda: self.covered)

    def set_alerts(self, *severities: str, ends=None) -> None:
        items = [{"id": f"a{i}", "event": "Flood Warning", "severity": severity, "headline": "h", "onset": None,
                  "ends": None if ends is None else ends.isoformat(), "sent": None}
                 for i, severity in enumerate(severities)]
        self.alerts = EntityData(str(len(items)), MappingProxyType({"alerts": items}))
        self.on_change()


class FakeSports:
    """The built-in scores: `set_state` wakes the runner like a poller announce does."""

    def __init__(self) -> None:
        self.state = None
        self.on_change = lambda: None

    def entity(self, _team: str) -> EntityData | None:
        return None if self.state is None else EntityData(self.state, MappingProxyType({}))

    def set_state(self, state: str | None) -> None:
        self.state = state
        self.on_change()


class Harness:
    """A runner on fakes. `outcomes` scripts the per-source remuxers in the order they are made:
    None starts at once, an exception fails the start, "hang" waits (see FakeSourceRemuxer)."""

    def __init__(self, tmp_path, sender=None, outcomes=None, start=at(FRI, 12), value=None, configured=True,
                 ha_view=lambda ha: ha) -> None:
        self.clock = FakeClock(start)
        self.sender = sender or FakeSender()
        self.factory = FakeRemuxerFactory(outcomes)
        self.splicer = FakeSplicer()
        self.store = StateStore(tmp_path / "state.json")
        self.settings = FakeSettings(value or settings())
        self.ha = FakeHaStates()
        self.now_playing = FakeNowPlaying()
        self.weather = FakeWeather()
        self.sports = FakeSports()
        self.zone = NY  # tests reassign it (and sun.tz) to move the home
        self.sun = FakeSun(NY)
        self.runner = Runner(lambda: self.zone, self.sender, self.factory, self.splicer, self.store, self.clock,
                             self.settings, self.sun, ha_view(self.ha), max_sleep_s=FAKE_MAX_SLEEP_S, configured=configured,
                             now_playing=self.now_playing, weather=self.weather.readers(),
                             sports=self.sports.entity)
        self.sports.on_change = self.runner.sports_changed
        self.weather.on_change = self.runner.weather_changed
        self.ha.on_change = self.runner.ha_changed
        self.now_playing.on_change = self.runner.now_playing_changed
        self.task: asyncio.Task | None = None

    async def __aenter__(self):
        self.task = asyncio.create_task(self.runner.run())
        await settle()
        return self

    async def __aexit__(self, *exc):
        await self.runner.shutdown()
        await asyncio.wait_for(self.task, 1)

    async def play_now(self, source_id=None, duration_min=None) -> None:
        await self.runner.play_now(source_id, duration_min)
        await settle()  # let the start task reach SessionStarted

    async def stop(self) -> None:
        await self.runner.stop()
        await settle()

    async def ring(self, entity_id=BELL, before="2026-12-15T10:00:00", after="2026-12-15T10:05:00", **attrs) -> None:
        """A live change of an event entity, as the HA client reports it."""
        self.runner.ha_entity_changed(entity_id, EntityData(before, {}), EntityData(after, attrs))
        await settle()

    def assert_no_resources(self) -> None:
        """Invariant: after any end, no running ffmpeg, no open session and no spliced playlist."""
        assert self.factory.running == []
        assert self.sender.open_sessions == []
        assert not self.splicer.is_open

    def status(self) -> dict:
        return self.runner.status()

    @property
    def state(self) -> str:
        return self.status()["state"]

    @property
    def playing(self) -> tuple[str, str] | None:
        cur = self.status()["current"]
        return None if cur is None or self.state != "playing" else (cur["rule_id"], cur["source_id"])

    def params(self) -> list:
        """What each source pipeline was asked to play, in start order; hold cards are not shows."""
        return [p for r in self.factory.instances for p in r.params if not isinstance(p, HoldParams)]

    def urls(self) -> list[str]:
        return [p.url for p in self.params()]


async def test_the_migrated_rule_plays_through_its_window_then_stops(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(GOLDEN_START - timedelta(seconds=1))
        assert h.state == "idle" and h.sender.calls == 0
        await h.clock.advance_to(GOLDEN_START)
        assert h.playing == ("golden-hour", "camera")
        assert h.urls() == [HARBOR.url] and len(h.sender.open_sessions) == 1
        cur = h.status()["current"]
        assert (cur["rule_name"], cur["source_name"], cur["start"], cur["until"]) == (
            "Golden-Hour", "Camera", GOLDEN_START, GOLDEN_END)
        await h.clock.advance_to(GOLDEN_END)
        assert h.state == "idle"
        h.assert_no_resources()
        assert h.status()["last_show"]["reason"] == "window_closed"
        assert h.status()["next_window"]["start"] == at(SAT, 18, 15)


async def test_a_higher_rule_preempts_with_one_cut_in_the_same_session_then_the_lower_resumes(tmp_path):
    async with Harness(tmp_path, value=settings(SCHED, GOLDEN)) as h:
        await h.clock.advance_to(GOLDEN_START)
        assert h.playing == ("golden-hour", "camera")
        await h.clock.advance_to(at(FRI, 18, 30))
        assert h.playing == ("sched", "sky")
        assert h.urls() == [HARBOR.url, SKY.url]
        assert h.factory.instances[0].stops == 1 and h.sender.sessions[0].stops == 0
        assert h.sender.calls == 1 and h.splicer.cuts == [0, 1]
        await h.clock.advance_to(at(FRI, 19))
        assert h.playing == ("golden-hour", "camera")
        assert h.status()["current"]["start"] == GOLDEN_START
        assert h.urls() == [HARBOR.url, SKY.url, HARBOR.url]


@pytest.mark.parametrize("ending", ["receiver_stopped", "taken_over", "stop"])
async def test_a_dismissal_suppresses_only_that_activation_and_the_next_rule_takes_over(tmp_path, ending):
    late = rule("late", {"type": "schedule", "days": ["fri", "sat"], "start": "18:00", "end": "20:00"},
                source_id="sky")
    async with Harness(tmp_path, value=settings(GOLDEN, late)) as h:
        await h.clock.advance_to(at(FRI, 18, 20))
        assert h.playing == ("golden-hour", "camera")
        if ending == "stop":
            await h.stop()
        else:
            h.sender.sessions[-1].end(EndReason(ending))
        await h.clock.advance(1)
        assert h.playing == ("late", "sky")
        assert h.status()["last_show"]["reason"] == ("stopped" if ending == "stop" else ending)
        saved = StateStore(tmp_path / "state.json").load()
        assert saved.suppressions == (Suppression("golden-hour", GOLDEN_START, GOLDEN_END),)
        await h.clock.advance_to(at(FRI, 19, 10))
        assert h.playing == ("late", "sky")  # golden stays dismissed for this activation
        h.settings.value = settings(GOLDEN)
        h.runner.settings_changed()
        await h.clock.advance_to(at(SAT, 18, 15))
        assert h.playing == ("golden-hour", "camera")  # tomorrow's activation plays


async def test_retry_exhaustion_suppresses_and_falls_through_to_the_next_rule(tmp_path):
    late = rule("late", {"type": "schedule", "days": ["fri"], "start": "18:15", "end": "20:00"}, source_id="sky")
    sender = FakeSender([DeviceUnreachable("no route")] * 4)
    async with Harness(tmp_path, sender=sender, value=settings(GOLDEN, late)) as h:
        await h.clock.advance_to(GOLDEN_START)
        await h.clock.advance(15 + 60 + 180 + 1)
        assert sender.calls == 5
        assert h.playing == ("late", "sky")
        assert h.status()["last_show"]["rule_id"] == "golden-hour"


async def test_starts_that_never_play_retry_quickly_whatever_the_configured_delays_say(tmp_path):
    slow = RetryConfig(count=5, delays_s=(100, 200))
    sender = FakeSender([NotPlaying("never reported Playing")] * 6)
    async with Harness(tmp_path, sender=sender, value=settings(retry=slow)) as h:
        await h.clock.advance_to(GOLDEN_START)
        for calls, delay in enumerate((3, 3, 10, 30, 100), start=1):
            await h.clock.advance(delay - 1)
            assert sender.calls == calls and h.status()["retry_attempt"] == calls
            await h.clock.advance(1)
            assert sender.calls == calls + 1
        assert h.state == "idle"
        h.assert_no_resources()


async def test_a_receiver_taken_over_between_quick_retries_is_left_alone(tmp_path):
    sender = FakeSender([NotPlaying("never reported Playing"), ReceiverBusy("another sender is playing")])
    async with Harness(tmp_path, sender=sender) as h:
        await h.clock.advance_to(GOLDEN_START)
        await h.clock.advance(600)
        assert sender.calls == 2 and h.state == "idle"
        assert h.status()["last_show"]["reason"] == "taken_over"


async def test_hiccups_hours_apart_in_a_long_ha_show_never_exhaust_its_retries(tmp_path):
    async with Harness(tmp_path, value=settings(NOISY)) as h:
        h.ha.set(NOISE, "on")
        await h.clock.advance(1)
        assert h.playing == ("noise", "sky")
        for _ in range(RETRY.count + 2):
            await h.clock.advance(11 * 60)
            h.sender.sessions[-1].end(EndReason.CONNECTION_LOST)
            await h.clock.advance(1)
            assert h.state == "retrying" and h.status()["retry_attempt"] == 1
            await h.clock.advance(RETRY.delays_s[0])
            assert h.playing == ("noise", "sky")


async def test_remux_failure_mid_play_holds_the_session_then_retries_the_same_activation(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(GOLDEN_START)
        h.factory.last.fail("ffmpeg exited 1")
        await h.clock.advance(1)
        assert h.state == "retrying"
        assert h.sender.open_sessions == [h.sender.sessions[0]]  # the session rides out the retry on the hold card
        assert h.status()["last_show"]["reason"] == "connection_lost"
        await h.clock.advance(15)
        assert h.playing == ("golden-hour", "camera") and h.sender.calls == 1


async def test_remux_start_failure_retries(tmp_path):
    async with Harness(tmp_path, outcomes=[RemuxStartFailed("timed out")]) as h:
        await h.clock.advance_to(GOLDEN_START)
        assert h.state == "retrying" and h.sender.calls == 0
        await h.clock.advance(15)
        assert h.state == "playing"


async def test_receiver_busy_at_start_suppresses_without_playing(tmp_path):
    async with Harness(tmp_path, sender=FakeSender([ReceiverBusy("busy")])) as h:
        await h.clock.advance_to(GOLDEN_START)
        assert h.state == "idle"
        assert h.status()["last_end_reason"] == "taken_over"
        h.assert_no_resources()
        await h.clock.advance_to(GOLDEN_END - timedelta(minutes=1))
        assert h.sender.calls == 1


async def test_credentials_rejected_halts_for_good(tmp_path):
    async with Harness(tmp_path, sender=FakeSender([CredentialsRejected("pair-verify rejected")])) as h:
        await h.clock.advance_to(GOLDEN_START)
        assert h.state == "halted"
        assert "pair-verify" in h.status()["error"] and h.status()["error_at"] is not None
        h.assert_no_resources()
        await h.play_now("sky")
        await h.clock.advance_to(at(SAT, 18, 30))
        assert h.sender.calls == 1 and "pair-verify" in h.status()["error"]


async def test_skip_today_goes_idle_play_now_still_plays_and_rules_resume_after_midnight(tmp_path):
    night = rule("night", {"type": "schedule", "days": ["fri", "sat"], "start": "23:00", "end": "01:00"})
    async with Harness(tmp_path, value=settings(GOLDEN, night)) as h:
        await h.clock.advance_to(at(FRI, 18, 20))
        await h.runner.skip_today()
        assert h.state == "backoff_today" and h.status()["backoff_cause"] == "skipped"
        assert h.status()["skip_until"] == at(SAT, 0)
        h.assert_no_resources()
        await h.play_now("sky")
        assert h.playing == ("manual", "sky")
        await h.stop()
        assert h.state == "backoff_today"
        await h.clock.advance_to(at(FRI, 23, 30))
        assert h.state == "backoff_today"
        await h.clock.advance_to(at(SAT, 0))
        assert h.playing == ("night", "camera")
        assert StateStore(tmp_path / "state.json").load().skip_until is None


async def test_an_ha_flip_wakes_the_loop_at_once_and_hold_after_ends_it(tmp_path):
    async with Harness(tmp_path, value=settings(NOISY, GOLDEN)) as h:
        await h.clock.advance(60)
        h.ha.set(NOISE, "on")
        await settle()
        assert h.playing == ("noise", "sky")
        assert h.status()["current"]["until"] is None
        h.ha.set(NOISE, "off")
        await settle()
        assert h.status()["current"]["until"] == at(FRI, 12, 6)
        await h.clock.advance(5 * 60 - 1)
        assert h.playing == ("noise", "sky")
        await h.clock.advance(1)
        assert h.state == "idle"


ETA_ENTITY = "sensor.order_eta"
EXPIRING = rule("order", {"type": "ha_state", "entity_id": NOISE, "match": {"equals": "on"}, "hold_after_min": 5,
                          "expires": {"entity": ETA_ENTITY, "attribute": "eta", "after_min": 5}}, source_id="sky")


async def test_an_eta_expiry_ends_the_show_with_no_ha_event_and_wakes_for_it(tmp_path):
    async with Harness(tmp_path, value=settings(EXPIRING)) as h:
        h.ha.entities[ETA_ENTITY] = EntityData("on", {"eta": at(FRI, 12, 10).isoformat()})
        h.ha.set(NOISE, "on")
        await settle()
        assert h.playing == ("order", "sky")
        assert h.status()["current"]["until"] == at(FRI, 12, 15)
        await h.clock.advance_to(at(FRI, 12, 15) - timedelta(seconds=1))
        assert h.playing == ("order", "sky")
        await h.clock.advance(1)
        assert h.state == "idle"
        await h.clock.advance(3600)  # the match is still true: it stays dismissed
        assert h.state == "idle"


async def test_an_eta_pushed_later_by_an_attribute_only_change_is_picked_up_at_the_old_wake(tmp_path):
    """HA reports no state change for it, so nothing wakes the runner early: the old end's wake re-reads the ETA."""
    async with Harness(tmp_path, value=settings(EXPIRING)) as h:
        h.ha.entities[ETA_ENTITY] = EntityData("on", {"eta": at(FRI, 12, 10).isoformat()})
        h.ha.set(NOISE, "on")
        await settle()
        h.ha.entities[ETA_ENTITY] = EntityData("on", {"eta": at(FRI, 12, 40).isoformat()})
        await h.clock.advance_to(at(FRI, 12, 15))
        assert h.playing == ("order", "sky")
        assert h.status()["current"]["until"] == at(FRI, 12, 45)
        await h.clock.advance_to(at(FRI, 12, 45))
        assert h.state == "idle"


async def test_an_eta_that_is_already_past_does_not_start_the_show(tmp_path):
    async with Harness(tmp_path, value=settings(EXPIRING)) as h:
        h.ha.entities[ETA_ENTITY] = EntityData("on", {"eta": at(FRI, 11, 0).isoformat()})
        h.ha.set(NOISE, "on")
        await settle()
        assert h.state == "idle" and h.sender.calls == 0


async def test_rematching_inside_the_hold_extends_without_a_restart(tmp_path):
    async with Harness(tmp_path, value=settings(NOISY)) as h:
        h.ha.set(NOISE, "on")
        await settle()
        h.ha.set(NOISE, "off")
        await h.clock.advance(120)
        h.ha.set(NOISE, "on")
        await h.clock.advance(600)
        assert h.playing == ("noise", "sky")
        assert h.sender.calls == 1 and len(h.factory.instances) == 1


async def test_ha_disconnect_ends_a_playing_ha_rule_after_its_hold(tmp_path):
    async with Harness(tmp_path, value=settings(NOISY)) as h:
        h.ha.set(NOISE, "on")
        await settle()
        h.ha.connected = False
        h.runner.ha_changed()
        await h.clock.advance(5 * 60)
        assert h.state == "idle"
        assert h.status()["ha"] == "disconnected"


async def test_disabled_runs_only_play_now(tmp_path):
    async with Harness(tmp_path, value=settings(GOLDEN, enabled=False)) as h:
        await h.clock.advance_to(GOLDEN_START + timedelta(minutes=1))
        assert h.state == "idle" and h.sender.calls == 0
        assert h.status()["next"] is None
        await h.play_now()
        assert h.playing == ("manual", "camera")
        assert h.status()["current"]["until"] == GOLDEN_START + timedelta(minutes=61)


async def test_play_now_picks_the_given_source_and_lasts_an_hour(tmp_path):
    async with Harness(tmp_path) as h:
        await h.play_now("sky")
        assert h.playing == ("manual", "sky") and h.urls() == [SKY.url]
        await h.clock.advance(3600)
        assert h.state == "idle"
        h.assert_no_resources()


async def test_play_now_again_on_the_same_source_extends_without_a_restart(tmp_path):
    async with Harness(tmp_path) as h:
        await h.play_now("sky")
        await h.clock.advance(1800)
        await h.play_now("sky")
        assert len(h.factory.instances) == 1
        assert h.status()["current"]["until"] == at(FRI, 13, 30)


async def test_play_now_with_a_duration_ends_then_rules_resume(tmp_path):
    lunch = rule("lunch", {"type": "schedule", "days": ["fri"], "start": "12:03", "end": "13:00"})
    async with Harness(tmp_path, value=settings(lunch)) as h:
        await h.play_now("sky", 5)
        assert h.playing == ("manual", "sky")
        assert h.status()["current"]["until"] == at(FRI, 12, 5)
        await h.clock.advance(5 * 60)
        assert h.playing == ("lunch", "camera")


async def test_a_shorter_push_on_the_same_source_never_shortens_it(tmp_path):
    async with Harness(tmp_path) as h:
        await h.play_now("sky", 120)
        await h.clock.advance(60)
        await h.play_now("sky", 5)
        assert len(h.factory.instances) == 1
        assert h.status()["current"]["until"] == at(FRI, 14, 0)


async def test_a_longer_push_on_the_same_source_extends_it(tmp_path):
    async with Harness(tmp_path) as h:
        await h.play_now("sky", 5)
        await h.clock.advance(60)
        await h.play_now("sky", 30)
        assert h.status()["current"]["until"] == at(FRI, 12, 31)


async def test_a_push_on_a_different_source_replaces_the_current_one(tmp_path):
    async with Harness(tmp_path) as h:
        await h.play_now("sky", 120)
        await h.play_now("camera", 5)
        assert h.playing == ("manual", "camera")
        assert h.status()["current"]["until"] == at(FRI, 12, 5)


async def test_play_now_without_a_source_uses_the_first_enabled_rules_source(tmp_path):
    off_sched = rule("sched", SCHED.trigger.model_dump(), source_id="sky", enabled=False)
    async with Harness(tmp_path, value=settings(off_sched, GOLDEN)) as h:
        await h.play_now()
        assert h.playing == ("manual", "camera")


async def test_play_now_rejects_an_unknown_source_and_needs_a_source(tmp_path):
    async with Harness(tmp_path) as h:
        with pytest.raises(UnknownSource):
            await h.play_now("nope")
        h.settings.value = EffectiveSettings(enabled=True, retry=RETRY, sources=(), rules=())
        with pytest.raises(NoSource):
            await h.play_now()
        assert h.sender.calls == 0


async def test_stop_during_play_now_clears_it_and_suppresses_nothing(tmp_path):
    async with Harness(tmp_path, value=settings(GOLDEN)) as h:
        await h.clock.advance_to(at(FRI, 18))
        await h.play_now("sky")
        await h.clock.advance_to(GOLDEN_START + timedelta(minutes=1))
        assert h.playing == ("manual", "sky")
        await h.stop()
        assert h.playing == ("golden-hour", "camera")
        assert StateStore(tmp_path / "state.json").load().suppressions == ()


async def test_stop_while_idle_is_a_no_op(tmp_path):
    async with Harness(tmp_path) as h:
        await h.stop()
        await h.clock.advance_to(GOLDEN_START)
        assert h.playing == ("golden-hour", "camera")


async def test_a_restart_inside_a_suppressed_window_does_not_replay_that_rule(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(at(FRI, 18, 20))
        await h.stop()
    async with Harness(tmp_path, start=at(FRI, 18, 40)) as h2:
        assert h2.state == "idle" and h2.sender.calls == 0
        await h2.clock.advance_to(at(SAT, 18, 15))
        assert h2.playing == ("golden-hour", "camera")
        assert StateStore(tmp_path / "state.json").load().suppressions == ()  # pruned once expired


async def test_a_legacy_backoff_until_restores_as_skip(tmp_path):
    (tmp_path / "state.json").write_text(
        '{"backoff_until": "%s", "backoff_cause": "stopped"}' % at(SAT, 18, 15).isoformat())
    async with Harness(tmp_path, start=at(FRI, 18, 20)) as h:
        assert h.state == "backoff_today"
        await h.clock.advance_to(at(SAT, 18, 15))
        assert h.playing == ("golden-hour", "camera")


async def test_settings_change_that_removes_the_playing_rule_stops_it(tmp_path):
    async with Harness(tmp_path, value=settings(GOLDEN, SCHED)) as h:
        await h.clock.advance_to(GOLDEN_START)
        h.settings.value = settings(SCHED)
        h.runner.settings_changed()
        await settle()
        assert h.state == "idle"
        h.assert_no_resources()


async def test_late_end_from_a_stopped_session_is_ignored(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(GOLDEN_START)
        first = h.sender.sessions[0]
        first.cancel_on_stop = False  # its end future stays live after we stop it
        await h.stop()
        await h.play_now("sky")
        assert h.state == "playing" and len(h.sender.sessions) == 2
        first.end(EndReason.RECEIVER_STOPPED)  # stale: must not touch the new session
        await h.clock.advance(1)
        assert h.playing == ("manual", "sky")


async def test_shutdown_while_playing_tears_down(tmp_path):
    h = Harness(tmp_path)
    async with h:
        await h.clock.advance_to(GOLDEN_START)
        assert h.state == "playing"
    assert h.task.done() and h.task.exception() is None
    h.assert_no_resources()


async def test_status_rules_outlook_sun_events_and_until_kind(tmp_path):
    capped = rule("noise", {"type": "ha_state", "entity_id": NOISE, "match": {"equals": "on"},
                            "hold_after_min": 5, "max_min": 30}, source_id="sky")
    async with Harness(tmp_path, value=settings(capped, GOLDEN)) as h:
        status = h.status()
        assert status["rules"] == [{"rule_id": "noise", "at": None}, {"rule_id": "golden-hour", "at": GOLDEN_START}]
        assert status["sun"]["today"] == {
            "sunrise": at(FRI, 7), "sunset": at(FRI, 19),
            "golden_hour_morning": {"start": at(FRI, 6, 30), "end": at(FRI, 7, 30)},
            "golden_hour_evening": {"start": at(FRI, 18, 30), "end": at(FRI, 19, 30)}}
        assert status["sun"]["tomorrow"]["sunset"] == at(SAT, 19)
        h.ha.set(NOISE, "on")
        await h.clock.advance(1)
        cur = h.status()["current"]
        assert (cur["until_kind"], cur["max_until"]) == ("sensor", at(FRI, 12, 30))
        h.ha.set(NOISE, "off")
        await h.clock.advance(60)
        cur = h.status()["current"]
        assert (cur["until_kind"], cur["until"]) == ("hold", at(FRI, 12, 5) + timedelta(seconds=1))  # cleared at 12:00:01
        await h.clock.advance_to(GOLDEN_START + timedelta(minutes=1))
        assert h.status()["current"]["until_kind"] == "window"
        await h.play_now("sky")
        assert h.status()["current"]["until_kind"] == "manual"


async def test_status_next_and_ha_fields(tmp_path):
    async with Harness(tmp_path, value=settings(NOISY, GOLDEN)) as h:
        status = h.status()
        assert status["next"] == {"rule_id": "golden-hour", "rule_name": "Golden-Hour", "at": GOLDEN_START}
        assert status["ha"] == "connected" and status["current"] is None and status["skip_until"] is None
        assert status["sunset_today"] == at(FRI, 19) and status["sunset_tomorrow"] == at(SAT, 19)
    async with Harness(tmp_path, value=settings(NOISY)) as h2:
        assert h2.status()["next"] == {"rule_id": "noise", "rule_name": "Noise", "at": None}


async def test_session_started_at_and_retry_at(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(GOLDEN_START)
        assert h.status()["session_started_at"] == GOLDEN_START
        h.factory.last.fail("x")
        await h.clock.advance(1)
        assert h.status()["retry_at"] == GOLDEN_START + timedelta(seconds=15)
        assert h.status()["session_started_at"] is None


async def test_a_failing_state_save_does_not_break_the_show(tmp_path):
    async with Harness(tmp_path) as h:
        (tmp_path / "state.json").mkdir()  # os.replace onto a directory fails
        await h.clock.advance_to(GOLDEN_START)
        await h.stop()
        await h.clock.advance_to(GOLDEN_END)
        assert h.state == "idle" and h.status()["last_show"]["reason"] == "stopped"


async def test_restored_state_prunes_expired_records(tmp_path):
    old = Suppression("golden-hour", at(FRI, 1), at(FRI, 2))
    StateStore(tmp_path / "state.json").save(Persisted(suppressions=(old,), skip_until=at(FRI, 3)))
    async with Harness(tmp_path) as h:
        assert h.state == "idle" and h.status()["skip_until"] is None
        await h.clock.advance_to(GOLDEN_START)
        assert h.playing == ("golden-hour", "camera")


# ---- resume ------------------------------------------------------------------

async def test_resume_from_skip_goes_idle_then_starts_the_matching_rule(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(at(FRI, 18, 20))
        await h.runner.skip_today()
        assert h.state == "backoff_today"
        await h.runner.resume()
        await settle()
        assert h.playing == ("golden-hour", "camera")
        assert h.status()["skip_until"] is None and h.status()["paused"] == {"skip_until": None, "suppressed": []}


async def test_resume_clears_a_stop_suppression_and_the_same_activation_plays_again(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(at(FRI, 18, 20))
        await h.stop()
        assert h.state == "idle"
        paused = h.status()["paused"]
        assert [(s["rule_id"], s["rule_name"], s["until"]) for s in paused["suppressed"]] == [
            ("golden-hour", "Golden-Hour", GOLDEN_END)]
        await h.runner.resume()
        await settle()
        assert h.playing == ("golden-hour", "camera")
        assert h.sender.calls == 2
        assert h.status()["paused"]["suppressed"] == []


async def test_resume_lets_a_suppressed_higher_rule_preempt_the_lower_one(tmp_path):
    async with Harness(tmp_path, value=settings(SCHED, GOLDEN)) as h:
        await h.clock.advance_to(at(FRI, 18, 35))
        assert h.playing == ("sched", "sky")
        await h.stop()
        assert h.playing == ("golden-hour", "camera")
        await h.runner.resume()
        await settle()
        assert h.playing == ("sched", "sky")
        assert h.sender.calls == 2 and h.sender.sessions[1].stops == 0  # the higher rule was cut in, no restart
        assert len(h.sender.open_sessions) == 1


async def test_resume_during_manual_play_leaves_manual_playing(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(at(FRI, 18, 20))
        await h.stop()
        await h.play_now("sky")
        await h.runner.resume()
        await settle()
        assert h.playing == ("manual", "sky")
        assert h.status()["paused"]["suppressed"] == []


async def test_resume_with_nothing_paused_is_a_no_op(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(at(FRI, 18, 20))
        calls = h.sender.calls
        await h.runner.resume()
        await settle()
        assert h.playing == ("golden-hour", "camera") and h.sender.calls == calls
    async with Harness(tmp_path, start=at(FRI, 12)) as idle:
        await idle.runner.resume()
        assert idle.state == "idle"


async def test_resumed_state_is_persisted_so_a_restart_does_not_bring_the_pause_back(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(at(FRI, 18, 20))
        await h.runner.skip_today()
        await h.runner.resume()
        saved = StateStore(tmp_path / "state.json").load()
        assert saved.skip_until is None and saved.suppressions == ()
    async with Harness(tmp_path, start=at(FRI, 18, 40)) as h2:
        assert h2.playing == ("golden-hour", "camera")


async def test_paused_omits_expired_entries(tmp_path):
    old = Suppression("golden-hour", GOLDEN_START, at(FRI, 11))
    StateStore(tmp_path / "state.json").save(Persisted(suppressions=(old,)))
    async with Harness(tmp_path) as h:
        assert h.status()["paused"] == {"skip_until": None, "suppressed": []}


# ---- card sources ------------------------------------------------------------------------------

CARD = CardSource(id="delivery", name="Delivery", kind="card",
                  card=Card(title="Delivery", fields=(CardField(label="PIN", entity_id="sensor.pin"),)))
CARD_SCHED = rule("food", {"type": "schedule", "days": ["fri"], "start": "18:30", "end": "19:00"},
                  source_id="delivery")


def card_settings(*rules) -> EffectiveSettings:
    return EffectiveSettings(enabled=True, retry=RETRY, sources=(HARBOR, SKY, CARD), rules=rules)


async def test_a_switch_from_a_stream_to_a_card_and_back_cuts_inside_one_session(tmp_path):
    async with Harness(tmp_path, value=card_settings(CARD_SCHED, GOLDEN)) as h:
        await h.clock.advance_to(GOLDEN_START)
        assert h.playing == ("golden-hour", "camera")
        await h.clock.advance_to(at(FRI, 18, 30))
        assert h.playing == ("food", "delivery")
        assert h.factory.instances[0].stops == 1 and h.sender.calls == 1
        await h.clock.advance_to(at(FRI, 19))
        assert h.playing == ("golden-hour", "camera")
        assert h.params() == [HARBOR_PARAMS, CardParams("delivery"),
                                    HARBOR_PARAMS]


async def test_a_card_start_failure_retries_like_a_stream(tmp_path):
    failure = RemuxStartFailed("card feed failed to start: RuntimeError")
    async with Harness(tmp_path, outcomes=[failure], value=card_settings(CARD_SCHED)) as h:
        await h.clock.advance_to(at(FRI, 18, 30))
        assert h.state == "retrying" and h.sender.calls == 0
        await h.clock.advance(15)
        assert h.playing == ("food", "delivery")
        assert h.params() == [CardParams("delivery")] * 2  # the failed start, then the retry


async def test_play_now_on_a_card_plays_it(tmp_path):
    async with Harness(tmp_path, value=card_settings(GOLDEN)) as h:
        await h.play_now("delivery")
        assert h.playing == ("manual", "delivery")
        assert h.params() == [CardParams("delivery")]


async def test_v1_status_keeps_its_shape_while_a_card_plays(tmp_path, aiohttp_client):
    from director.api import STATUS_FIELDS, build_api_app

    async with Harness(tmp_path, value=card_settings(GOLDEN)) as h:
        await h.play_now("delivery")
        client = await aiohttp_client(build_api_app(h.runner))
        data = await (await client.get("/status")).json()
        assert list(data) == list(STATUS_FIELDS) and data["state"] == "playing"


# ---- receiver setup (wizard): suspend, resume, unconfigured ---------------------------------

from director.receiver_runtime import ReceiverNotReady  # noqa: E402


async def test_suspend_while_playing_stops_the_session_and_remuxer_before_the_ack(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(GOLDEN_START)
        assert h.playing is not None
        await h.runner.suspend_receiver()  # no settle: teardown must already be done
        h.assert_no_resources()
        assert h.state == "setup" and h.status()["receiver"] == "setup"


async def test_no_rule_fires_while_suspended_even_past_a_due_time(tmp_path):
    async with Harness(tmp_path) as h:
        await h.runner.suspend_receiver()
        await h.clock.advance_to(at(FRI, 18, 30))
        assert h.sender.calls == 0 and h.factory.instances == []
        await h.runner.resume_receiver(False)
        await settle()
        assert h.playing == ("golden-hour", "camera")
        assert h.status()["receiver"] == "ready"


async def test_resume_with_a_new_receiver_from_halted_plays_the_due_rule(tmp_path):
    async with Harness(tmp_path, sender=FakeSender([CredentialsRejected("pair-verify rejected")])) as h:
        await h.clock.advance_to(GOLDEN_START)
        assert h.state == "halted" and h.status()["receiver"] == "halted"
        await h.runner.suspend_receiver()
        await h.runner.resume_receiver(False)
        assert h.state == "halted"
        await h.runner.suspend_receiver()
        await h.runner.resume_receiver(True)
        await settle()
        assert h.playing == ("golden-hour", "camera")
        assert h.status()["error"] is None and h.status()["receiver"] == "ready"


async def test_an_unconfigured_boot_evaluates_nothing(tmp_path):
    async with Harness(tmp_path, configured=False) as h:
        await h.clock.advance_to(GOLDEN_START)
        assert h.sender.calls == 0 and h.factory.instances == []
        assert h.state == "unconfigured" and h.status()["receiver"] == "unconfigured"
        await h.runner.suspend_receiver()
        await h.runner.resume_receiver(True)
        await settle()
        assert h.playing == ("golden-hour", "camera")


@pytest.mark.parametrize("command", ["play_now", "skip_today", "resume"])
@pytest.mark.parametrize("setup", ["unconfigured", "suspended"])
async def test_commands_need_a_ready_receiver(tmp_path, command, setup):
    async with Harness(tmp_path, configured=setup != "unconfigured") as h:
        if setup == "suspended":
            await h.runner.suspend_receiver()
        with pytest.raises(ReceiverNotReady):
            await getattr(h.runner, command)()
        assert h.sender.calls == 0


# ---- Now Playing --------------------------------------------------------------------------------

TV_TIME = rule("tv-time", {"type": "now_playing", "device_id": "living-room", "apps": ["com.netflix.Netflix"],
                           "hold_after_min": 5}, source_id="sky")


async def test_a_now_playing_wakeup_starts_the_rule_and_a_pause_holds_then_stops(tmp_path):
    from director.now_playing_state import NpState

    async with Harness(tmp_path, value=settings(TV_TIME)) as h:
        h.now_playing.set("living-room", NpState("connected", "playing", app_id="com.google.ios.youtube"))
        await settle()
        assert h.state == "idle"
        h.now_playing.set("living-room", NpState("connected", "playing", app_id="com.netflix.Netflix"))
        await settle()
        assert h.playing == ("tv-time", "sky")
        assert h.status()["current"]["until_kind"] == "sensor"
        await h.clock.advance(600)
        h.now_playing.set("living-room", NpState("connected", "paused", app_id="com.netflix.Netflix"))
        await settle()
        assert h.playing == ("tv-time", "sky") and h.status()["current"]["until_kind"] == "hold"
        await h.clock.advance(5 * 60 - 1)
        assert h.playing == ("tv-time", "sky")
        await h.clock.advance(1)
        assert h.state == "idle"
        h.assert_no_resources()


TV_SOURCE = NowPlayingSource(id="den-tv", name="Den TV", kind="now_playing", now_playing=NowPlaying(device_id="den"))
TV_SCHED = rule("tv", {"type": "schedule", "days": ["fri"], "start": "18:30", "end": "19:00"}, source_id="den-tv")


async def test_a_switch_from_a_stream_to_now_playing_and_back_cuts_inside_one_session(tmp_path):
    settings = EffectiveSettings(enabled=True, retry=RETRY, sources=(HARBOR, SKY, TV_SOURCE), rules=(TV_SCHED, GOLDEN))
    async with Harness(tmp_path, value=settings) as h:
        await h.clock.advance_to(GOLDEN_START)
        await h.clock.advance_to(at(FRI, 18, 30))
        assert h.playing == ("tv", "den-tv")
        assert h.factory.instances[0].stops == 1 and h.sender.calls == 1
        await h.clock.advance_to(at(FRI, 19))
        assert h.playing == ("golden-hour", "camera")
        assert h.params() == [HARBOR_PARAMS, CardParams("den-tv"), HARBOR_PARAMS]


SPEAKER = rule("speaker", {"type": "now_playing", "entity_id": "media_player.kitchen_speaker", "apps": ["Spotify"],
                           "hold_after_min": 0}, source_id="sky")


async def test_an_ha_player_trigger_starts_from_the_hub_snapshot_keyed_by_entity_id(tmp_path):
    from director.now_playing_state import NpState

    async with Harness(tmp_path, value=settings(SPEAKER)) as h:
        h.now_playing.set("media_player.kitchen_speaker",
                          NpState("connected", "playing", app_id="ha.kitchen_speaker", app_name="Spotify", title="x"))
        await settle()
        assert h.playing == ("speaker", "sky")
        h.now_playing.set("media_player.kitchen_speaker",
                          NpState("connected", "idle", app_id="ha.kitchen_speaker", app_name="Spotify"))
        await settle()
        assert h.state == "idle"


# ---- what the remuxer plays for a stream: the copy/crop path, or the composite path ------------

from director.config import CropConfig  # noqa: E402
from director.remuxer import CompositeParams  # noqa: E402
from director.rules import StreamOverlay  # noqa: E402
from director.runner import remux_params  # noqa: E402

PANEL = StreamOverlay(card=Card(title="Print", layout="progress", progress={"end": 0},
                                fields=(CardField(label="Done", entity_id="sensor.print_end"),)))
SQUARE = CropConfig(x=0, y=0, w=720, h=720)


def test_a_plain_url_stream_is_composited_too_for_the_shared_header():
    src = StreamSource(id="cam", name="Cam", url="rtsp://cam.lan/x", crop=SQUARE)
    assert remux_params(src) == CompositeParams("cam", "rtsp://cam.lan/x", None, SQUARE, panel=False)


def test_a_url_stream_with_an_overlay_is_composited():
    src = StreamSource(id="cam", name="Cam", url="rtsp://cam.lan/x", crop=SQUARE, overlay=PANEL)
    assert remux_params(src) == CompositeParams("cam", "rtsp://cam.lan/x", None, SQUARE, panel=True)


@pytest.mark.parametrize("overlay", [None, PANEL])
def test_a_camera_stream_is_composited_with_or_without_its_overlay(overlay):
    src = StreamSource(id="printer", name="Printer", camera_entity="camera.printer", overlay=overlay)
    assert remux_params(src) == CompositeParams("printer", None, "camera.printer", None, panel=overlay is not None)


async def test_status_sun_times_follow_a_zone_change_on_the_next_call(tmp_path):
    async with Harness(tmp_path) as h:
        assert h.status()["sun"]["today"]["sunset"].utcoffset() == at(FRI, 19).utcoffset()
        h.zone = h.sun.tz = DEN
        sunset = h.status()["sun"]["today"]["sunset"]
        assert sunset.tzinfo is DEN and (sunset.hour, sunset.minute) == (19, 0)


async def test_a_skip_saved_before_a_zone_change_keeps_its_instant_and_a_new_skip_uses_the_new_zone(tmp_path):
    async with Harness(tmp_path, value=settings(GOLDEN)) as h:
        await h.clock.advance_to(at(FRI, 18, 20))
        await h.runner.skip_today()
        saved = h.status()["skip_until"]
        assert saved == at(SAT, 0)
        h.zone = h.sun.tz = DEN
        assert h.status()["skip_until"] == saved  # the same UTC instant, not midnight in Denver
        await h.runner.resume()
        await h.runner.skip_today()
        assert h.status()["skip_until"] == datetime.combine(SAT, time(0), tzinfo=DEN)



# ---- weather rules -------------------------------------------------------------------------------------

STORM = rule("storm", {"type": "weather", "condition": "alert", "min_severity": "severe", "hold_after_min": 5,
                       "max_min": None}, source_id="sky")


async def test_a_weather_rule_plays_within_one_tick_of_an_alert_arriving_and_is_released_after_the_hold(tmp_path):
    async with Harness(tmp_path, value=settings(STORM)) as h:
        assert h.state == "idle"
        h.weather.set_alerts("Severe")
        await settle()
        assert h.playing == ("storm", "sky")
        assert h.status()["current"]["until_kind"] == "sensor"
        h.weather.set_alerts()  # the alert clears
        await h.clock.advance(1)
        assert h.status()["current"]["until_kind"] == "hold"
        await h.clock.advance(5 * 60 + 1)
        assert h.state == "idle"


GAME = rule("game", {"type": "sports", "team": "sports.nba_18"}, source_id="sky")


async def test_a_sports_rule_plays_while_the_game_is_live_and_ends_the_moment_it_is_final(tmp_path):
    async with Harness(tmp_path, value=settings(GAME)) as h:
        h.sports.set_state("PRE")
        await settle()
        assert h.state == "idle"
        h.sports.set_state("IN")
        await settle()
        assert h.playing == ("game", "sky")
        h.sports.set_state("POST")  # the final linger is not live, and there is no hold
        await settle()
        assert h.state == "idle"


async def test_a_weather_rule_ignores_an_alert_below_its_floor(tmp_path):
    async with Harness(tmp_path, value=settings(STORM)) as h:
        h.weather.set_alerts("Moderate", "Minor")
        await settle()
        assert h.state == "idle"


async def test_the_cap_ends_a_weather_rule_even_while_the_alert_stays(tmp_path):
    capped = rule("storm", {"type": "weather", "condition": "alert", "max_min": 30}, source_id="sky")
    async with Harness(tmp_path, value=settings(capped)) as h:
        h.weather.set_alerts("Extreme")
        await settle()
        assert h.playing == ("storm", "sky")
        assert h.status()["current"]["max_until"] == at(FRI, 12, 30)
        await h.clock.advance_to(at(FRI, 12, 30))
        assert h.state == "idle"


async def test_a_weather_rule_works_with_home_assistant_disconnected(tmp_path):
    async with Harness(tmp_path, value=settings(STORM)) as h:
        h.ha.connected = False
        h.weather.set_alerts("Severe")
        await settle()
        assert h.playing == ("storm", "sky") and h.status()["ha"] == "disconnected"


async def test_status_reports_whether_each_built_in_source_is_ready(tmp_path):
    async with Harness(tmp_path, value=settings(STORM)) as h:
        assert h.status()["weather"] == {"alerts": "waiting", "rain": "waiting"}
        h.weather.covered = False
        assert h.status()["weather"]["alerts"] == "not_covered"
        h.weather.covered = True
        h.weather.set_alerts()
        assert h.status()["weather"]["alerts"] == "ok"


# ---- ha_event pop-ups ---------------------------------------------------------------------------------


def bell(show_for_s=30, source_id="sky", **trigger) -> Rule:
    return rule("bell", {"type": "ha_event", "entity_id": BELL, "event_types": None, "show_for_s": show_for_s,
                         **trigger}, source_id=source_id)


LUNCH = rule("lunch", {"type": "schedule", "days": ["fri"], "start": "12:00", "end": "13:00"})


async def test_a_ring_pops_the_camera_up_then_goes_back_to_the_show(tmp_path):
    async with Harness(tmp_path, value=settings(bell(), LUNCH)) as h:
        assert h.playing == ("lunch", "camera")
        await h.ring()
        assert h.playing == ("bell", "sky")
        current = h.status()["current"]
        assert (current["until_kind"], current["until"]) == ("window", at(FRI, 12) + timedelta(seconds=30))
        await h.clock.advance(29)
        assert h.playing == ("bell", "sky")
        await h.clock.advance(2)  # the window ends on the clock, with no other wake
        assert h.playing == ("lunch", "camera")


async def test_a_ring_inside_the_window_extends_the_pop_up_without_a_restart(tmp_path):
    async with Harness(tmp_path, value=settings(bell())) as h:
        await h.ring()
        await h.clock.advance(20)
        await h.ring(after="2026-12-15T10:06:00")
        await h.clock.advance(20)
        assert h.playing == ("bell", "sky") and len(h.factory.instances) == 1
        await h.clock.advance(11)
        assert h.state == "idle"


async def test_a_play_now_interrupted_by_a_pop_up_resumes_after_it(tmp_path):
    async with Harness(tmp_path, value=settings(bell())) as h:
        await h.play_now("camera", 10)
        assert h.playing == ("manual", "camera")
        await h.ring()
        assert h.playing == ("bell", "sky")
        await h.clock.advance(31)
        assert h.playing == ("manual", "camera")
        assert h.status()["current"]["until"] == at(FRI, 12, 10)


async def test_a_play_now_that_expired_during_the_pop_up_does_not_resume(tmp_path):
    async with Harness(tmp_path, value=settings(bell(show_for_s=120), LUNCH)) as h:
        await h.play_now("camera", 1)
        await h.ring()
        assert h.playing == ("bell", "sky")
        await h.clock.advance(121)
        assert h.playing == ("lunch", "camera")  # the rules decide, not the lapsed Play now


async def test_a_pop_up_dropped_by_a_busy_receiver_is_not_retried(tmp_path):
    async with Harness(tmp_path, sender=FakeSender([ReceiverBusy("busy")]), value=settings(bell())) as h:
        await h.ring()
        assert h.state == "idle" and h.sender.calls == 1
        await h.clock.advance(10)
        await h.ring(after="2026-12-15T10:06:00")  # a re-fire in the same window stays dropped
        await h.clock.advance(60)
        assert h.state == "idle" and h.sender.calls == 1
        h.assert_no_resources()


async def test_a_pop_up_stopped_by_the_user_stays_stopped_for_the_window(tmp_path):
    async with Harness(tmp_path, value=settings(bell())) as h:
        await h.ring()
        await h.stop()
        assert h.state == "idle"
        await h.ring(after="2026-12-15T10:06:00")
        assert h.state == "idle"


async def test_a_restart_loses_an_open_window(tmp_path):
    async with Harness(tmp_path, value=settings(bell())) as first:
        await first.ring()
        assert first.playing == ("bell", "sky")
    async with Harness(tmp_path, value=settings(bell())) as second:
        assert second.state == "idle"


async def test_a_ring_of_another_entity_or_type_does_nothing(tmp_path):
    async with Harness(tmp_path, value=settings(bell(event_types=["person"]))) as h:
        await h.ring(event_type="vehicle")
        await h.ring(entity_id="event.garage", event_type="person")
        assert h.state == "idle"
