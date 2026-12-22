"""The runner's seamless switching: one AirPlay session across source changes, holds and
retries inside it, and everything closed when nothing is desired. Fake clock, no sleeps."""

import logging

import pytest

from director.end_reason import EndReason
from director.remuxer import CompositeParams, HoldParams, RemuxStartFailed
from director.settings import EffectiveSettings
from director.state_store import StateStore
from tests.test_runner import FRI, HARBOR, NOISE, RETRY, SKY, Harness, at, rule

DAY = {"type": "schedule", "days": ["fri"], "start": "10:00", "end": "23:00"}
START = at(FRI, 12)
SLOT = 5 * 60
BROKEN = RemuxStartFailed("ffmpeg exited 1 before the stream was ready")


def rot(id, source_id):
    return rule(id, DAY, source_id=source_id, mode="rotate")


def plain(id, source_id):
    return rule(id, DAY, source_id=source_id)


ALARM = rule("alarm", {"type": "ha_state", "entity_id": NOISE, "match": {"equals": "on"}, "hold_after_min": 1},
             source_id="sky")


def settings_of(*rules) -> EffectiveSettings:
    return EffectiveSettings(enabled=True, retry=RETRY, sources=(HARBOR, SKY), rules=rules, rotate_interval_s=300)


class SeamlessHarness(Harness):
    def __init__(self, tmp_path, *rules, outcomes=None, **kw) -> None:
        super().__init__(tmp_path, value=settings_of(*rules), start=START, outcomes=outcomes, **kw)
        self.state_path = tmp_path / "state.json"

    def assert_closed(self) -> None:
        assert self.factory.running == []
        assert self.sender.open_sessions == []
        assert not self.splicer.is_open

    def sources(self) -> list:
        return [r.params[-1] for r in self.factory.instances]

    def suppressed(self) -> set[str]:
        return {s.rule_id for s in StateStore(self.state_path).load().suppressions}


def stream(source) -> CompositeParams:
    return CompositeParams(source.id, source.url, source.camera_entity, source.crop, source.overlay is not None)


async def test_rotation_over_two_cycles_is_one_session_with_one_cut_per_switch(tmp_path):
    async with SeamlessHarness(tmp_path, rot("a", "camera"), rot("b", "sky")) as h:
        assert h.playing == ("a", "camera")
        for i in range(4):
            await h.clock.advance(SLOT)
            assert h.factory.running == [h.factory.last]  # the old pipeline stopped after the cut
        assert h.playing == ("a", "camera")
        assert h.sender.calls == 1 and h.sender.sessions[0].stops == 0
        assert h.splicer.cuts == [0, 1, 2, 3, 4]
        assert h.factory.dirs == [h.splicer.source_dir(k) for k in range(5)]
        assert h.sources() == [stream(HARBOR), stream(SKY)] * 2 + [stream(HARBOR)]
        assert h.splicer.events.count(("open",)) == 1


async def test_a_take_over_preempting_rotation_and_rotation_resuming_stay_in_one_session(tmp_path):
    async with SeamlessHarness(tmp_path, ALARM, rot("a", "camera"), rot("b", "camera")) as h:
        h.ha.set(NOISE, "on")
        await h.clock.advance(1)
        assert h.playing == ("alarm", "sky")
        h.ha.set(NOISE, "off")
        await h.clock.advance(61)
        assert h.state == "playing" and h.status()["current"]["rule_id"] in ("a", "b")
        assert h.sender.calls == 1 and h.sender.sessions[0].stops == 0
        assert len(h.splicer.cuts) == 3


async def test_nothing_desired_closes_the_session_the_pipelines_and_the_splicer(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await h.clock.advance_to(at(FRI, 23))
        assert h.state == "idle"
        assert h.splicer.events[-1] == ("close",)
        h.assert_closed()


@pytest.mark.parametrize("how", ["stop", "suspend", "shutdown"])
async def test_stop_suspend_and_shutdown_close_everything(tmp_path, how):
    h = SeamlessHarness(tmp_path, plain("a", "camera"), outcomes=[None, "hang"])
    async with h:
        h.settings.value = settings_of(plain("a", "sky"))  # a switch is pending when we stop
        h.runner.settings_changed()
        await h.clock.advance(1)
        assert len(h.factory.running) == 2
        if how == "stop":
            await h.stop()
        elif how == "suspend":
            await h.runner.suspend_receiver()
        if how != "shutdown":
            h.assert_closed()
    h.assert_closed()


async def test_an_incoming_source_that_fails_holds_until_its_retry_splices_in(tmp_path):
    async with SeamlessHarness(tmp_path, rot("a", "camera"), rot("b", "sky"),
                               outcomes=[None, BROKEN, "hang", None]) as h:
        live = h.factory.instances[0]
        await h.clock.advance(SLOT)
        hold = h.factory.instances[2]
        assert hold.params == [HoldParams("Sky")]
        assert live.running and h.splicer.cuts == [0]  # the outgoing source feeds while the hold warms
        hold.release()
        await h.clock.advance(0)
        assert h.splicer.cuts == [0, 2] and not live.running and h.state == "retrying"
        await h.clock.advance(15)
        assert h.splicer.cuts == [0, 2, 3] and not hold.running
        assert h.playing == ("b", "sky")
        assert h.sender.calls == 1 and h.sender.sessions[0].stops == 0


async def test_exhausted_retries_with_nothing_else_eligible_end_the_session(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera"),
                               outcomes=[None, None, BROKEN, None, BROKEN, None, BROKEN, None]) as h:
        h.factory.instances[0].fail("no new segment for 20 s")
        await h.clock.advance(15 + 60 + 180 + 1)
        assert h.state == "idle" and h.suppressed() == {"a"}
        assert h.sender.calls == 1 and h.sender.sessions[0].stops == 1
        h.assert_closed()


async def test_exhausted_retries_with_another_rule_eligible_switch_to_it(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera"), plain("b", "sky"),
                               outcomes=[None, None, BROKEN, None, BROKEN, None, BROKEN, None, None]) as h:
        h.factory.instances[0].fail("ffmpeg exited 1")
        await h.clock.advance(15 + 60 + 180 + 1)
        assert h.playing == ("b", "sky") and h.suppressed() == {"a"}
        assert h.sender.calls == 1 and h.sender.sessions[0].stops == 0


async def test_a_live_source_failure_holds_then_retries_only_that_source(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        h.factory.instances[0].fail("ffmpeg exited 1")
        await h.clock.advance(1)
        assert h.state == "retrying" and h.splicer.cuts == [0, 1]
        assert h.sender.sessions[0].stops == 0
        assert h.sender.sessions[0].source_failures == [("ffmpeg exited 1", False)]
        await h.clock.advance(15)
        assert h.playing == ("a", "camera")
        assert h.sources() == [stream(HARBOR), HoldParams("Camera"), stream(HARBOR)]
        assert h.sender.calls == 1 and h.factory.running == [h.factory.last]
        assert h.status()["last_show"]["reason"] == "connection_lost"


async def test_a_hold_card_that_cannot_start_restarts_the_session_once(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera"), outcomes=[None, BROKEN]) as h:
        h.factory.instances[0].fail("ffmpeg exited 1")
        await h.clock.advance(1)
        assert h.sender.sessions[0].stops == 1 and h.state == "retrying"
        await h.clock.advance(15)
        assert h.playing == ("a", "camera") and h.sender.calls == 2
        assert h.splicer.events.count(("open",)) == 2


@pytest.mark.parametrize("reason", [EndReason.TAKEN_OVER, EndReason.RECEIVER_STOPPED])
async def test_a_receiver_end_mid_switch_dismisses_the_incoming_rule_and_its_rotation(tmp_path, reason):
    async with SeamlessHarness(tmp_path, rot("a", "camera"), rot("b", "sky"), rot("c", "camera"),
                               outcomes=[None, "hang"]) as h:
        await h.clock.advance(SLOT)
        incoming = h.factory.last
        h.sender.sessions[0].end(reason)
        await h.clock.advance(1)
        assert h.state == "idle" and h.suppressed() == {"a", "b", "c"}
        assert h.status()["last_show"]["rule_id"] == "b"
        assert incoming.stops >= 1
        h.assert_closed()


async def test_a_late_failure_of_the_outgoing_source_during_a_switch_is_dropped(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera"), outcomes=[None, "hang"]) as h:
        h.settings.value = settings_of(plain("a", "sky"))
        h.runner.settings_changed()
        await h.clock.advance(1)
        h.factory.instances[0].fail("ffmpeg exited 1")
        await h.clock.advance(1)
        assert h.state == "starting" and not any(isinstance(p, HoldParams) for p in h.sources())
        h.factory.last.release()
        await h.clock.advance(0)
        assert h.playing == ("a", "sky") and h.splicer.cuts == [0, 1]


async def test_a_late_ready_from_a_superseded_switch_is_dropped(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera"), outcomes=[None, "hang", "hang"]) as h:
        await h.play_now("sky")
        b = h.factory.last
        await h.play_now("camera")
        c = h.factory.last
        assert not b.running and b.stops >= 1
        assert len(h.factory.running) <= 2
        b.release()  # too late: its switch was cancelled
        await h.clock.advance(0)
        assert h.splicer.cuts == [0] and h.state == "starting"
        c.release()
        await h.clock.advance(0)
        assert h.splicer.cuts == [0, 2] and h.playing == ("manual", "camera")
        assert h.factory.running == [c]


async def test_playing_since_follows_the_current_source(tmp_path):
    async with SeamlessHarness(tmp_path, rot("a", "camera"), rot("b", "sky")) as h:
        first = h.status()["session_started_at"]
        await h.clock.advance(SLOT)
        assert h.status()["session_started_at"] > first


async def test_a_splice_that_cannot_link_is_a_failed_switch(tmp_path):
    async with SeamlessHarness(tmp_path, rot("a", "camera"), rot("b", "sky")) as h:
        h.splicer.fail_cuts = 1
        await h.clock.advance(SLOT)
        assert h.state == "retrying" and isinstance(h.sources()[-1], HoldParams)
        assert h.sender.sessions[0].stops == 0


# ---- our own source dying is never a receiver_stopped dismissal ----------------------------------


async def switch_pending_with_dead_live_source(h) -> None:
    await h.clock.advance(SLOT)  # the switch to b hangs
    h.factory.instances[0].fail("no new segment for 20 s")
    await h.clock.advance(1)


async def test_a_live_failure_during_a_pending_switch_still_cuts_the_switch_in(tmp_path):
    async with SeamlessHarness(tmp_path, rot("a", "camera"), rot("b", "sky"), outcomes=[None, "hang"]) as h:
        await switch_pending_with_dead_live_source(h)
        assert h.sender.sessions[0].source_failures == [("no new segment for 20 s", False)]
        h.factory.last.release()
        await h.clock.advance(0)
        assert h.playing == ("b", "sky") and h.splicer.cuts == [0, 1]
        assert h.sender.calls == 1 and h.sender.sessions[0].stops == 0


async def test_a_receiver_close_after_a_live_failure_during_a_switch_is_a_retry_not_a_dismissal(tmp_path):
    async with SeamlessHarness(tmp_path, rot("a", "camera"), rot("b", "sky"), outcomes=[None, "hang"]) as h:
        await switch_pending_with_dead_live_source(h)
        await h.clock.advance(10)  # the receiver starves well past the sender's 3 s grace
        h.sender.sessions[0].end(EndReason.RECEIVER_STOPPED)
        await h.clock.advance(1)
        assert h.suppressed() == set()
        assert h.state == "retrying" and h.status()["last_end_reason"] == "connection_lost"
        await h.clock.advance(15)
        assert h.state == "playing" and h.sender.calls == 2


async def test_a_receiver_close_while_the_hold_card_warms_is_a_retry_not_a_dismissal(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera"), outcomes=[None, "hang"]) as h:
        h.factory.instances[0].fail("ffmpeg exited 1")
        await h.clock.advance(10)  # the hold card is still warming
        h.sender.sessions[0].end(EndReason.RECEIVER_STOPPED)
        await h.clock.advance(1)
        assert h.suppressed() == set() and h.state == "retrying"


async def test_once_a_new_source_is_cut_in_a_receiver_stop_dismisses_again(tmp_path):
    async with SeamlessHarness(tmp_path, rot("a", "camera"), rot("b", "sky"), outcomes=[None, "hang"]) as h:
        await switch_pending_with_dead_live_source(h)
        h.factory.last.release()
        await h.clock.advance(1)
        h.sender.sessions[0].end(EndReason.RECEIVER_STOPPED)
        await h.clock.advance(1)
        assert h.suppressed() == {"a", "b"} and h.state == "idle"


def session_start_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("session start:")]


async def test_a_session_start_logs_the_source_kind_and_no_previous_session(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="director.seamless")
    async with SeamlessHarness(tmp_path, plain("a", "sky")):
        pass
    assert session_start_lines(caplog) == ["session start: source=composite/h264 previous_end=none"]


async def test_a_session_start_logs_how_long_ago_the_previous_session_ended(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="director.seamless")
    async with SeamlessHarness(tmp_path, plain("a", "sky")) as h:
        await h.stop()
        await h.clock.advance(27)
        await h.play_now()
    assert session_start_lines(caplog)[-1] == "session start: source=composite/h264 previous_end=27s"


async def test_each_session_is_played_from_its_own_url_and_a_switch_keeps_it(tmp_path):
    async with SeamlessHarness(tmp_path, rot("a", "camera"), rot("b", "sky")) as h:
        first = h.sender.sessions[0].url
        assert first == h.splicer.url()
        await h.clock.advance(SLOT)  # a seamless switch inside the session
        assert h.splicer.url() == first and h.sender.calls == 1
        await h.stop()
        await h.play_now()
        assert h.sender.sessions[-1].url == h.splicer.url() != first


def _unwritable(*_args):
    raise OSError(28, "No space left on device")


@pytest.mark.parametrize("step", ["open", "source_dir"])
async def test_an_unwritable_playlist_dir_is_a_retryable_start_failure(tmp_path, step):
    h = SeamlessHarness(tmp_path, plain("a", "camera"))
    working = getattr(h.splicer, step)
    setattr(h.splicer, step, _unwritable)
    async with h:
        assert h.state == "retrying" and h.sender.calls == 0
        setattr(h.splicer, step, working)
        await h.clock.advance(15)
        assert h.playing == ("a", "camera") and h.sender.calls == 1
