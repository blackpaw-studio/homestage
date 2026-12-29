"""A session ended for a stuck pause (the receiver stopped answering), as the runner sees it: the same show in
a new session, on the usual backoff, and nothing recorded as someone stopping it. A pause the receiver does
answer is in test_runner_waiting. Fake clock, no sleeps."""

from dataclasses import dataclass
from datetime import timedelta

import pytest

from director.config import Credentials, RetryConfig
from director.end_reason import EndReason
from director.sender import NotPlaying, Sender
from director.state_store import StateStore
from tests.fakes import FakeAtv, FakeSender, FakeStream, settle
from tests.test_runner import GOLDEN, GOLDEN_END, GOLDEN_START, Harness, settings
from tests.test_runner_seamless import SLOT, SeamlessHarness, plain, rot, settings_of
from tests.test_sender import DEVICE

SECOND = timedelta(seconds=1)
NO_RETRIES = RetryConfig(count=0, delays_s=(15,))


def suppressions(tmp_path) -> tuple:
    return StateStore(tmp_path / "state.json").load().suppressions


async def pause_out(h: Harness) -> None:
    """The sender gives up on a paused session."""
    h.sender.sessions[-1].end(EndReason.STUCK_PAUSED)
    await settle()


@pytest.mark.parametrize("retry", [None, NO_RETRIES])
async def test_a_stuck_pause_restarts_the_same_show_after_15_s_without_suppressing_it(tmp_path, retry):
    value = settings(GOLDEN) if retry is None else settings(GOLDEN, retry=retry)
    async with Harness(tmp_path, value=value) as h:
        await h.clock.advance_to(GOLDEN_START)
        await pause_out(h)
        assert h.state == "retrying" and h.sender.open_sessions == []
        assert h.status()["last_show"]["reason"] == "stuck_paused"
        await h.clock.advance(14)
        assert h.sender.calls == 1
        await h.clock.advance(1)
        assert h.playing == ("golden-hour", "camera") and h.sender.calls == 2
        assert suppressions(tmp_path) == ()


async def test_a_session_that_pauses_again_each_time_backs_off_and_is_then_dismissed(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(GOLDEN_START)
        for calls, delay in enumerate((15, 60, 180), start=1):
            await h.clock.advance(40)  # plays briefly
            await pause_out(h)
            await h.clock.advance(delay - 1)
            assert h.sender.calls == calls
            await h.clock.advance(1)
            assert h.sender.calls == calls + 1
        await h.clock.advance(40)
        await pause_out(h)
        assert h.state == "idle"
        assert [s.rule_id for s in suppressions(tmp_path)] == ["golden-hour"]
        h.assert_no_resources()


async def test_a_restart_that_never_plays_takes_the_quick_retries_and_shares_the_budget(tmp_path):
    failed = NotPlaying("never reported Playing")
    async with Harness(tmp_path, sender=FakeSender([None, failed, failed, failed])) as h:
        await h.clock.advance_to(GOLDEN_START)
        await pause_out(h)
        for calls, delay in enumerate((15, 3, 3), start=1):
            await h.clock.advance(delay - 1)
            assert h.sender.calls == calls
            await h.clock.advance(1)
            assert h.sender.calls == calls + 1
        assert h.state == "idle"
        assert [s.rule_id for s in suppressions(tmp_path)] == ["golden-hour"]


async def test_stopping_while_retrying_sends_no_further_play(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(GOLDEN_START)
        await pause_out(h)
        await h.stop()
        await h.clock.advance(600)
        assert h.state == "idle" and h.sender.calls == 1


async def test_the_window_closing_while_retrying_sends_no_further_play(tmp_path):
    async with Harness(tmp_path) as h:
        await h.clock.advance_to(GOLDEN_START)
        await h.clock.advance_to(GOLDEN_END - 5 * SECOND)
        await pause_out(h)
        await h.clock.advance(600)
        assert h.state == "idle" and h.sender.calls == 1
        h.assert_no_resources()


async def test_a_stuck_pause_during_a_source_switch_retries_the_incoming_show(tmp_path):
    async with SeamlessHarness(tmp_path, rot("a", "camera"), rot("b", "sky"),
                               outcomes=[None, "hang", None]) as h:
        await h.clock.advance(SLOT)
        incoming = h.factory.last
        await pause_out(h)
        assert h.state == "retrying" and incoming.stops >= 1
        h.assert_closed()
        await h.clock.advance(15)
        assert h.playing == ("b", "sky") and h.sender.calls == 2
        assert h.suppressed() == set()


# ---- with the real sender ------------------------------------------------------


@dataclass(frozen=True)
class RealSender:
    """A Sender on a harness's clock; `streams` holds one FakeStream per connection."""

    sender: Sender
    streams: list

    @classmethod
    def on(cls, clock) -> "RealSender":
        streams: list = []

        async def connect(device, credentials):
            streams.append(FakeStream())
            return FakeAtv(streams[-1])

        sender = Sender(DEVICE, Credentials("secret"), connect=connect,
                        environ={"AIRPLAY_MR_REGISTER": "1"}, busy_settle_s=0,
                        sleep=lambda s: clock().sleep(s), monotonic=lambda: clock().monotonic())
        return cls(sender, streams)


def pause(stream: FakeStream) -> None:
    stream.observer.on_now_playing("com.apple.TVAirPlay", None)
    stream.observer.on_now_playing("com.apple.TVAirPlay", "Paused")


async def test_a_paused_session_that_answers_nothing_is_replaced_by_a_new_one_for_the_same_show(tmp_path):
    real = RealSender.on(lambda: h.clock)
    h = Harness(tmp_path, sender=real.sender)
    async with h:
        await h.clock.advance_to(GOLDEN_START)
        pause(real.streams[0])
        await h.clock.advance(39)
        assert h.state == "waiting" and not real.streams[0].cancelled
        await h.clock.advance(1)
        assert h.state == "retrying" and real.streams[0].cancelled
        await h.clock.advance(15)
        assert h.playing == ("golden-hour", "camera") and len(real.streams) == 2
        assert h.status()["last_show"]["reason"] == "stuck_paused"
        assert suppressions(tmp_path) == ()


async def test_stopping_during_recovery_sends_no_play(tmp_path):
    real = RealSender.on(lambda: h.clock)
    h = Harness(tmp_path, sender=real.sender)
    async with h:
        await h.clock.advance_to(GOLDEN_START)
        pause(real.streams[0])
        await h.clock.advance(10)
        await h.stop()
        await h.clock.advance(600)
        assert real.streams[0].rate_calls == [] and len(real.streams) == 1


async def test_a_source_switch_while_paused_does_not_wait_for_the_recovery(tmp_path):
    real = RealSender.on(lambda: h.clock)
    h = SeamlessHarness(tmp_path, plain("a", "camera"), sender=real.sender)
    async with h:
        pause(real.streams[0])
        h.settings.value = settings_of(plain("a", "sky"))
        h.runner.settings_changed()
        await h.clock.advance(1)
        assert h.playing == ("a", "sky") and h.splicer.cuts == [0, 1]
        assert real.streams[0].rate_calls == [] and len(real.streams) == 1
