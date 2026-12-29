"""Waiting out a call: while the receiver keeps our session paused nothing new starts, and once it lets go a
new session starts at once for whatever is wanted then. Fake clock, no sleeps."""

from dataclasses import replace

import pytest

from director.end_reason import EndReason
from director.remuxer import HoldParams
from tests.fakes import LETS_GO, REFUSES, settle
from tests.test_runner import FRI, NOISE, at, bell, rule
from tests.test_runner_seamless import ALARM, SLOT, SeamlessHarness, plain, rot, settings_of
from tests.test_runner_stuck_pause import RealSender, pause

MORNING = rule("morning", {"type": "schedule", "days": ["fri"], "start": "10:00", "end": "12:30"})
MORNING_END = at(FRI, 12, 30)


async def hold(h) -> None:
    h.sender.sessions[-1].hold()
    await settle()


async def release(h) -> None:
    h.sender.sessions[-1].end(EndReason.RELEASED)
    await settle()


def assert_waiting(h, calls: int = 1) -> None:
    """Still the one paused session, with no other started, stopped or switched to."""
    assert h.state == "waiting"
    assert h.sender.calls == calls and len(h.sender.open_sessions) == 1


async def change_rules(h) -> None:
    h.settings.value = settings_of(plain("b", "sky"))
    h.runner.settings_changed()
    await settle()


async def sensor(h) -> None:
    h.ha.set(NOISE, "on")
    await settle()


async def doorbell(h) -> None:
    await h.ring()


async def next_slot(h) -> None:
    await h.clock.advance(SLOT)


# ---- the release ----------------------------------------------------------------------


async def test_the_same_show_starts_again_at_once_with_no_retry_spent_and_no_error(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await hold(h)
        assert_waiting(h)
        assert h.status()["current"]["rule_id"] == "a"
        await release(h)
        assert h.playing == ("a", "camera") and h.sender.calls == 2 and len(h.sender.open_sessions) == 1
        status = h.status()
        assert status["retry_attempt"] == 0 and status["retry_at"] is None and status["error"] is None
        assert status["last_show"]["reason"] == "released" and h.suppressed() == set()
        await h.clock.advance(600)
        assert h.sender.calls == 2


async def test_retries_used_before_the_hold_are_still_used_after_it(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        h.sender.sessions[0].end(EndReason.CONNECTION_LOST)
        await h.clock.advance(15)
        assert h.status()["retry_attempt"] == 1
        await hold(h)
        await release(h)
        assert h.playing == ("a", "camera") and h.status()["retry_attempt"] == 1


@pytest.mark.parametrize(
    "rules, change, wanted",
    [
        ([plain("a", "camera")], change_rules, ("b", "sky")),
        ([ALARM, plain("a", "camera")], sensor, ("alarm", "sky")),
        ([bell(show_for_s=600), plain("a", "camera")], doorbell, ("bell", "sky")),
        ([rot("a", "camera"), rot("b", "sky")], next_slot, ("b", "sky")),
    ],
)
async def test_a_change_while_waiting_starts_only_after_the_release(tmp_path, rules, change, wanted):
    async with SeamlessHarness(tmp_path, *rules) as h:
        assert h.playing == ("a", "camera")
        await hold(h)
        await change(h)
        await h.clock.advance(60)
        assert_waiting(h)
        assert len(h.factory.instances) == 1  # not even its source
        await release(h)
        assert h.playing == wanted and h.sender.calls == 2


async def test_a_pop_up_that_is_over_by_the_release_is_not_shown(tmp_path):
    async with SeamlessHarness(tmp_path, bell(show_for_s=30), plain("a", "camera")) as h:
        await hold(h)
        await h.ring()
        await h.clock.advance(31)
        await release(h)
        assert h.playing == ("a", "camera") and h.sender.calls == 2


async def test_the_rule_ending_while_waiting_is_decided_at_the_release(tmp_path):
    async with SeamlessHarness(tmp_path, MORNING) as h:
        await hold(h)
        await h.clock.advance_to(MORNING_END)
        await h.clock.advance(600)
        assert_waiting(h)
        await release(h)
        assert h.state == "idle" and h.sender.calls == 1
        h.assert_closed()


# ---- playing again in the same session ---------------------------------------------------


async def test_playing_again_carries_on_in_the_same_session(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await hold(h)
        h.sender.sessions[0].hold(False)
        await settle()
        assert h.playing == ("a", "camera")
        assert h.sender.calls == 1 and h.splicer.cuts == [0]


async def test_playing_again_catches_up_with_what_changed_in_the_same_session(tmp_path):
    async with SeamlessHarness(tmp_path, ALARM, plain("a", "camera")) as h:
        await hold(h)
        await sensor(h)
        h.sender.sessions[0].hold(False)
        await settle()
        assert h.playing == ("alarm", "sky") and h.sender.calls == 1


async def test_playing_again_after_the_rule_ended_closes_the_session(tmp_path):
    async with SeamlessHarness(tmp_path, MORNING) as h:
        await hold(h)
        await h.clock.advance_to(MORNING_END)
        h.sender.sessions[0].hold(False)
        await settle()
        assert h.state == "idle"
        h.assert_closed()


# ---- people ------------------------------------------------------------------------------


async def test_stop_while_waiting_ends_the_session_and_dismisses_the_show(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await hold(h)
        await h.stop()
        await h.clock.advance(600)
        assert h.state == "idle" and h.sender.calls == 1 and h.suppressed() == {"a"}
        assert h.status()["last_show"]["reason"] == "stopped"
        h.assert_closed()


async def stop(h) -> None:
    await h.stop()


async def receiver_closes(h) -> None:
    h.sender.sessions[-1].end(EndReason.RECEIVER_STOPPED)
    await settle()


async def taken_over(h) -> None:
    h.sender.sessions[-1].end(EndReason.TAKEN_OVER)
    await settle()


async def nothing(h) -> None:
    pass


async def sensor_again(h) -> None:
    """The held rule stops matching, its hold passes, and it matches afresh: a new activation."""
    h.ha.set(NOISE, "off")
    await h.clock.advance(120)
    await sensor(h)


ENDS = pytest.mark.parametrize("end", [stop, receiver_closes, taken_over])


async def assert_stays_off(h, calls: int = 1) -> None:
    await h.clock.advance(3600)
    assert h.state == "idle" and h.sender.calls == calls
    h.assert_closed()


@ENDS
@pytest.mark.parametrize(
    "rules, change, dismissed",
    [
        ([plain("a", "camera"), plain("b", "sky")], nothing, {"a", "b"}),
        ([ALARM, plain("a", "camera")], sensor, {"alarm", "a"}),
        ([plain("a", "camera")], change_rules, {"b"}),  # a is no longer a rule
        ([bell(show_for_s=600), plain("a", "camera")], doorbell, {"bell", "a"}),
        ([plain("a", "camera"), rot("b", "sky"), rot("c", "camera")], nothing, {"a", "b", "c"}),
    ],
)
async def test_someone_ending_the_show_while_waiting_brings_nothing_else_up(tmp_path, end, rules, change, dismissed):
    """The call is still on: the next rule in line must not take the screen from it."""
    async with SeamlessHarness(tmp_path, *rules) as h:
        assert h.playing == ("a", "camera")
        await hold(h)
        await change(h)
        await end(h)
        assert h.state == "idle" and h.suppressed() == dismissed
        await assert_stays_off(h)


@ENDS
async def test_a_new_activation_of_the_held_rule_is_dismissed_too(tmp_path, end):
    async with SeamlessHarness(tmp_path, ALARM) as h:
        await sensor(h)
        await hold(h)
        await sensor_again(h)
        await end(h)
        await assert_stays_off(h)


@ENDS
async def test_a_rule_that_matched_in_the_same_turn_is_dismissed_too(tmp_path, end):
    async with SeamlessHarness(tmp_path, ALARM, plain("a", "camera")) as h:
        await hold(h)
        h.ha.set(NOISE, "on")  # not evaluated yet when the show is ended
        await end(h)
        assert h.suppressed() == {"alarm", "a"}
        await assert_stays_off(h)


async def test_stopping_a_held_play_now_brings_no_rule_up(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await h.play_now("sky")
        await hold(h)
        await h.stop()
        assert h.suppressed() == {"a"}
        await assert_stays_off(h)


async def test_stopping_a_held_pop_up_brings_no_play_now_up(tmp_path):
    async with SeamlessHarness(tmp_path, bell(show_for_s=600)) as h:
        await h.play_now("sky")
        await h.ring()
        assert h.playing == ("bell", "sky")
        await hold(h)
        await h.stop()
        await assert_stays_off(h)


@ENDS
async def test_after_that_play_now_works_and_rules_due_later_start_on_time(tmp_path, end):
    later = rule("later", {"type": "schedule", "days": ["fri"], "start": "14:00", "end": "15:00"}, source_id="sky")
    async with SeamlessHarness(tmp_path, plain("a", "camera"), later) as h:
        await hold(h)
        await end(h)
        await h.play_now("sky", 5)
        assert h.playing == ("manual", "sky")
        await h.clock.advance(5 * 60)
        assert h.state == "idle"
        await h.clock.advance_to(at(FRI, 14))
        assert h.playing == ("later", "sky")


async def test_play_now_while_waiting_starts_at_once_in_a_new_session(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await hold(h)
        await h.play_now("sky")
        assert h.playing == ("manual", "sky")
        assert h.sender.calls == 2 and len(h.sender.open_sessions) == 1


async def test_play_now_again_while_waiting_starts_the_same_source_at_once(tmp_path):
    async with SeamlessHarness(tmp_path) as h:
        await h.play_now("sky")
        await hold(h)
        await h.play_now("sky")
        assert h.playing == ("manual", "sky") and h.sender.calls == 2


async def test_play_now_does_not_wait_for_a_pop_up_that_came_up_while_waiting(tmp_path):
    """A pop-up outranks Play now, as ever, but the person asked for the screen: neither waits."""
    async with SeamlessHarness(tmp_path, bell(show_for_s=30), plain("a", "camera")) as h:
        await hold(h)
        await h.ring()
        await h.play_now("camera")
        assert h.playing == ("bell", "sky") and h.sender.calls == 2
        await h.clock.advance(31)
        assert h.playing == ("manual", "camera") and h.sender.calls == 2


# ---- the session or its source failing while waiting ----------------------------------------


async def test_the_receiver_closing_the_session_dismisses_the_show(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await hold(h)
        h.sender.sessions[0].end(EndReason.RECEIVER_STOPPED)
        await h.clock.advance(600)
        assert h.state == "idle" and h.sender.calls == 1 and h.suppressed() == {"a"}
        h.assert_closed()


async def test_giving_up_on_the_hold_restarts_after_the_usual_delay(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await hold(h)
        h.sender.sessions[0].end(EndReason.STUCK_PAUSED)
        await h.clock.advance(14)
        assert h.state == "retrying" and h.sender.calls == 1
        await h.clock.advance(1)
        assert h.playing == ("a", "camera") and h.status()["last_show"]["reason"] == "stuck_paused"


async def test_a_source_that_dies_while_waiting_never_takes_the_screen(tmp_path):
    """Its retries would run out, end the session and start another over the call."""
    async with SeamlessHarness(tmp_path, plain("a", "camera"), plain("b", "sky")) as h:
        await hold(h)
        h.factory.instances[0].fail("no new segment for 20 s")
        await h.clock.advance(3600)
        assert_waiting(h)
        assert h.suppressed() == set()
        await release(h)
        assert h.playing == ("a", "camera") and h.sender.calls == 2


async def test_a_source_that_died_while_waiting_is_started_again_if_the_session_plays_on(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await hold(h)
        h.factory.instances[0].fail("no new segment for 20 s")
        await settle()
        h.sender.sessions[0].hold(False)
        await settle()
        assert h.playing == ("a", "camera") and h.sender.calls == 1 and h.splicer.cuts == [0, 1]


async def test_the_hold_card_dying_while_waiting_does_not_end_the_session(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        h.factory.instances[0].fail("no new segment for 20 s")
        await settle()
        card = h.factory.instances[1]
        assert card.params == [HoldParams("Camera")] and h.state == "retrying"
        await hold(h)
        card.fail("ffmpeg exited 1")
        await h.clock.advance(3600)
        assert_waiting(h)
        await release(h)
        assert h.playing == ("a", "camera") and h.sender.calls == 2


async def test_a_switch_under_way_when_the_hold_starts_may_finish_quietly(tmp_path):
    async with SeamlessHarness(tmp_path, rot("a", "camera"), rot("b", "sky"), outcomes=[None, "hang"]) as h:
        await h.clock.advance(SLOT)
        await hold(h)
        h.factory.last.release()
        await settle()
        assert_waiting(h)
        h.sender.sessions[0].hold(False)
        await settle()
        assert h.playing == ("b", "sky") and h.sender.calls == 1 and h.splicer.cuts == [0, 1]


# ---- a freeze that looks like a call, again and again ----------------------------------------------


HELD_AFTER_S = 15  # the session is held this long into a pause (see pause_recovery)


async def play_then_release(h, played: float) -> None:
    """The session plays for `played` seconds, pauses, and is held and released."""
    await h.clock.advance(played + HELD_AFTER_S)
    await hold(h)
    await h.clock.advance(7)
    await release(h)


async def three_short_releases(h) -> None:
    for calls in (2, 3, 4):
        await play_then_release(h, 10)
        assert h.state == "playing" and h.sender.calls == calls and h.status()["retry_attempt"] == 0


async def test_the_fourth_short_release_in_a_row_spends_a_retry(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await three_short_releases(h)
        await play_then_release(h, 59)
        assert h.state == "retrying" and h.status()["retry_attempt"] == 1
        assert h.status()["last_show"]["reason"] == "stuck_paused"
        await h.clock.advance(15)
        assert h.playing == ("a", "camera") and h.sender.calls == 5


async def test_a_show_that_keeps_being_released_is_given_up(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await three_short_releases(h)
        for delay in (15, 60, 180):
            await play_then_release(h, 10)
            await h.clock.advance(delay)
        await play_then_release(h, 10)
        await h.clock.advance(3600)
        assert h.state == "idle" and h.suppressed() == {"a"} and h.sender.calls == 7


async def test_changing_shows_does_not_start_the_count_again(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await three_short_releases(h)
        await change_rules(h)
        assert h.playing == ("b", "sky")
        await play_then_release(h, 10)
        assert h.state == "retrying"


async def test_a_minute_of_play_starts_the_count_again(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await three_short_releases(h)
        await play_then_release(h, 60)
        assert h.playing == ("a", "camera") and h.sender.calls == 5
        await play_then_release(h, 10)
        assert h.playing == ("a", "camera") and h.sender.calls == 6


async def test_quick_rotation_slots_in_one_steady_session_are_steady_play(tmp_path):
    rules = settings_of(rot("a", "camera"), rot("b", "sky"))
    async with SeamlessHarness(tmp_path, *rules.rules) as h:
        h.settings.value = replace(rules, rotate_interval_s=15)
        for _ in range(5):
            await play_then_release(h, 60)
            assert h.state == "playing"


@pytest.mark.parametrize("ask", ["play_now", "resume"])
async def test_a_person_asking_for_the_screen_starts_the_count_again(tmp_path, ask):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await three_short_releases(h)
        await (h.play_now("sky") if ask == "play_now" else h.runner.resume())
        await play_then_release(h, 10)
        assert h.state == "playing" and h.status()["retry_attempt"] == 0


# ---- races -----------------------------------------------------------------------------------


async def test_a_release_and_a_stop_in_the_same_turn_leave_nothing_running(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await hold(h)
        h.sender.sessions[0].end(EndReason.RELEASED)
        await h.stop()
        await h.clock.advance(600)
        assert h.state == "idle" and h.suppressed() == {"a"}
        h.assert_closed()


async def test_a_release_and_a_play_now_in_the_same_turn_start_one_session(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        await hold(h)
        h.sender.sessions[0].end(EndReason.RELEASED)
        await h.play_now("sky")
        assert h.playing == ("manual", "sky") and len(h.sender.open_sessions) == 1


async def test_a_hold_reported_by_a_session_already_replaced_is_ignored(tmp_path):
    async with SeamlessHarness(tmp_path, plain("a", "camera")) as h:
        old = h.sender.sessions[0]
        old.end(EndReason.CONNECTION_LOST)
        await h.clock.advance(15)
        old.hold()
        await settle()
        assert h.playing == ("a", "camera")


# ---- with the real sender ---------------------------------------------------------------------


async def test_a_call_is_waited_out_and_the_show_comes_back_once(tmp_path):
    real = RealSender.on(lambda: h.clock)
    h = SeamlessHarness(tmp_path, plain("a", "camera"), sender=real.sender)
    async with h:
        call = real.streams[0]
        call.answers = REFUSES
        pause(call)
        await h.clock.advance(300)
        assert h.state == "waiting" and len(real.streams) == 1 and not call.cancelled
        call.answers = LETS_GO
        await h.clock.advance(12)
        assert h.playing == ("a", "camera") and len(real.streams) == 2 and call.cancelled
        sent = len(call.rate_calls)
        await h.clock.advance(600)
        assert len(real.streams) == 2 and len(call.rate_calls) == sent
        assert h.status()["retry_attempt"] == 0 and h.status()["last_show"]["reason"] == "released"


async def test_stop_during_a_call_sends_no_more_probes_and_starts_nothing(tmp_path):
    real = RealSender.on(lambda: h.clock)
    h = SeamlessHarness(tmp_path, plain("a", "camera"), sender=real.sender)
    async with h:
        real.streams[0].answers = LETS_GO
        pause(real.streams[0])
        await h.clock.advance(21)  # one probe released, the second still being read
        await h.stop()
        await h.clock.advance(600)
        assert len(real.streams[0].rate_calls) == 2 and len(real.streams) == 1 and h.state == "idle"
