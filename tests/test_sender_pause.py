"""A receiver that pauses mid-session: send play again once, then end the session. Fake clock."""

from __future__ import annotations

import asyncio
import logging

import pytest

from director.end_reason import OUR_BUNDLE_ID, EndReason
from tests.fakes import FakeAtv, FakeStream, settle
from tests.test_sender import URL, GateSleep, connect_returning, sender, start_watched

TV = "com.apple.TVAirPlay"
OTHER_OWN = ["com.apple.airplayd", OUR_BUNDLE_ID]


async def playing_session(stream: FakeStream | None = None):
    """A confirmed session: our player has reported Playing."""
    stream = stream or FakeStream()
    task, clock, atv = await start_watched(stream)
    session = await asyncio.wait_for(task, 1)
    return session, stream, clock


def report(stream: FakeStream, state: str | None, bundle: str | None = TV) -> None:
    stream.observer.on_now_playing(bundle, state)


async def test_a_pause_that_never_resumes_gets_one_resend_then_ends_the_session(caplog):
    caplog.set_level(logging.INFO)
    session, stream, clock = await playing_session()
    report(stream, None)  # the receiver sends one right after Playing
    report(stream, "Paused")
    await clock.advance(29)
    assert stream.rate_calls == []
    await clock.advance(1)
    assert stream.rate_calls == [1.0] and not session.ended.done()
    await clock.advance(9)
    assert not session.ended.done()
    await clock.advance(1)
    assert session.ended.result() == EndReason.STUCK_PAUSED
    assert "paused for 30 s" in caplog.text
    assert "not Playing after 30 s; re-sent setRate -> 200" in caplog.text
    assert "still not playing 40 s after the pause" in caplog.text
    await session.stop()


async def test_playing_again_before_the_time_is_up_sends_nothing():
    session, stream, clock = await playing_session()
    report(stream, "Paused")
    await clock.advance(29)
    report(stream, "Playing")
    await clock.advance(100)
    assert stream.rate_calls == [] and not session.ended.done()
    await session.stop()


async def test_playing_after_the_resend_keeps_the_session(caplog):
    caplog.set_level(logging.INFO)
    session, stream, clock = await playing_session()
    stream.confirm_on_resend = True
    report(stream, "Paused")
    await clock.advance(100)
    assert stream.rate_calls == [1.0] and not session.ended.done()
    assert "playing again 30 s after the pause" in caplog.text
    await session.stop()


async def test_playing_late_in_the_wait_after_the_resend_keeps_the_session():
    session, stream, clock = await playing_session()
    report(stream, "Paused")
    await clock.advance(39)
    report(stream, "Playing")
    await clock.advance(100)
    assert stream.rate_calls == [1.0] and not session.ended.done()
    await session.stop()


async def test_playing_while_the_resend_is_in_flight_keeps_the_session_and_the_request():
    session, stream, clock = await playing_session()
    reply = asyncio.get_running_loop().create_future()
    answered = []

    async def slow_set_rate(rate):
        answered.append(await reply)
        return 200

    stream.observer.on_rate_control(slow_set_rate)
    report(stream, "Paused")
    await clock.advance(30)
    report(stream, "Playing")
    await clock.advance(1)
    reply.set_result("ok")
    await clock.advance(100)
    assert answered == ["ok"] and not session.ended.done()  # the request was not cancelled
    await session.stop()


async def test_a_repeated_pause_report_does_not_restart_the_wait():
    session, stream, clock = await playing_session()
    report(stream, "Paused")
    await clock.advance(20)
    report(stream, "Paused")
    await clock.advance(10)
    assert stream.rate_calls == [1.0]
    await session.stop()


async def test_a_report_without_a_state_neither_starts_nor_resolves_nor_restarts_the_wait():
    session, stream, clock = await playing_session()
    report(stream, None)
    await clock.advance(60)
    assert stream.rate_calls == []
    report(stream, "Paused")
    await clock.advance(20)
    report(stream, None)
    await clock.advance(10)
    assert stream.rate_calls == [1.0]
    await clock.advance(5)
    report(stream, None)
    await clock.advance(5)
    assert session.ended.result() == EndReason.STUCK_PAUSED
    await session.stop()


async def test_a_new_pause_straight_after_playing_gets_the_full_wait():
    session, stream, clock = await playing_session()
    report(stream, "Paused")
    await clock.advance(20)
    report(stream, "Playing")
    report(stream, "Paused")
    await clock.advance(29)
    assert stream.rate_calls == []
    await clock.advance(1)
    assert stream.rate_calls == [1.0]
    await session.stop()


async def test_a_resend_that_fails_still_ends_the_session():
    session, stream, clock = await playing_session()

    async def failing_set_rate(rate):
        raise ConnectionResetError("reset")

    stream.observer.on_rate_control(failing_set_rate)
    report(stream, "Paused")
    await clock.advance(40)
    assert session.ended.result() == EndReason.STUCK_PAUSED
    await session.stop()


async def test_a_session_without_a_set_rate_hook_still_ends():
    stream = FakeStream()

    async def play_url(url):
        from pyatv.protocols.raop.protocols.observer import PLAYBACK_OBSERVER

        stream.observer = obs = PLAYBACK_OBSERVER.get()
        await obs.before_play()
        obs.on_playing()
        stream.report_playing()
        await stream.finish

    stream.play_url = play_url
    session, stream, clock = await playing_session(stream)
    report(stream, "Paused")
    await clock.advance(40)
    assert session.ended.result() == EndReason.STUCK_PAUSED
    await session.stop()


# ---- armed only once play is confirmed ----------------------------------------


async def test_the_pause_before_the_first_playing_starts_nothing():
    stream = FakeStream(confirm=False)
    task, clock, atv = await start_watched(stream)
    report(stream, "Paused")
    await clock.advance(8)
    report(stream, "Playing")
    session = await asyncio.wait_for(task, 1)
    await clock.advance(100)
    assert stream.rate_calls == [] and not session.ended.done()
    await session.stop()


def stream_reporting(*reports: tuple[str | None, str | None]) -> FakeStream:
    """The receiver sends `reports` (bundle, state) before pyatv has told us playback started."""
    stream = FakeStream()

    async def play_url(url):
        from pyatv.protocols.raop.protocols.observer import PLAYBACK_OBSERVER

        stream.observer = obs = PLAYBACK_OBSERVER.get()
        await obs.before_play()
        obs.on_rate_control(stream.set_rate)
        for bundle, state in reports:
            report(stream, state, bundle)
        obs.on_playing()
        await stream.finish

    stream.play_url = play_url
    return stream


async def test_a_pause_that_lands_before_start_returns_is_still_recovered():
    session, stream, clock = await playing_session(stream_reporting((TV, "Playing"), (TV, "Paused"), (TV, None)))
    await clock.advance(30)
    assert stream.rate_calls == [1.0]
    await clock.advance(10)
    assert session.ended.result() == EndReason.STUCK_PAUSED
    await session.stop()


async def test_a_pause_already_over_when_start_returns_starts_nothing():
    session, stream, clock = await playing_session(stream_reporting((TV, "Playing"), (TV, "Paused"), (TV, "Playing")))
    await clock.advance(100)
    assert stream.rate_calls == [] and not session.ended.done()
    await session.stop()


# ---- a session that ends or stops is never sent play --------------------------


@pytest.mark.parametrize("after", [10, 35])
async def test_stop_during_recovery_sends_nothing_more(after):
    session, stream, clock = await playing_session()
    report(stream, "Paused")
    await clock.advance(after)
    sent = list(stream.rate_calls)
    await session.stop()
    await clock.advance(100)
    assert stream.rate_calls == sent and session.ended.cancelled()


async def test_stop_as_the_wait_expires_sends_nothing():
    stream, sleep = FakeStream(), GateSleep()
    session = await sender(connect_returning(FakeAtv(stream)), sleep=sleep).play(URL)
    report(stream, "Paused")
    await settle()
    sleep.gate.set()  # the timer has fired, but the recovery task has not run yet
    await session.stop()
    await settle()
    assert stream.rate_calls == [] and session.ended.cancelled()


@pytest.mark.parametrize(
    "end, reason",
    [
        (lambda stream: report(stream, "Playing", "com.google.ios.youtube"), EndReason.TAKEN_OVER),
        (lambda stream: stream.finish.set_exception(RuntimeError("player crashed")), EndReason.ERROR),
        (lambda stream: stream.observer.on_source_failed("ffmpeg exited 1"), EndReason.CONNECTION_LOST),
    ],
)
async def test_an_end_during_the_wait_keeps_its_reason_and_sends_nothing(end, reason):
    session, stream, clock = await playing_session()
    report(stream, "Paused")
    await clock.advance(10)
    end(stream)
    await clock.advance(100)
    assert stream.rate_calls == [] and session.ended.result() == reason
    await session.stop()


async def test_a_receiver_close_just_before_the_resend_is_due_sends_nothing():
    session, stream, clock = await playing_session()
    report(stream, "Paused")
    await clock.advance(29)
    stream.observer.on_channel_lost("control", None)  # its 3 s grace crosses the 30 s mark
    report(stream, "Paused")
    await clock.advance(100)
    assert stream.rate_calls == [] and session.ended.result() == EndReason.RECEIVER_STOPPED
    await session.stop()


async def test_a_receiver_close_during_the_wait_after_the_resend_keeps_its_reason():
    session, stream, clock = await playing_session()
    report(stream, "Paused")
    await clock.advance(39)
    stream.observer.on_channel_lost("event", None)  # its grace outlasts the 40 s give-up
    await clock.advance(100)
    assert stream.rate_calls == [1.0] and session.ended.result() == EndReason.RECEIVER_STOPPED
    await session.stop()


@pytest.mark.parametrize("bundle", ["com.apple.Music", None])
async def test_another_clients_or_an_unattributed_pause_starts_nothing(bundle):
    session, stream, clock = await playing_session()
    report(stream, "Paused", bundle)
    await clock.advance(100)
    assert stream.rate_calls == [] and not session.ended.done()
    await session.stop()


# ---- only the client that is playing can pause us -----------------------------


@pytest.mark.parametrize("bundle", OTHER_OWN)
async def test_a_pause_from_a_client_that_is_not_playing_starts_nothing(bundle):
    session, stream, clock = await playing_session()
    report(stream, "Paused", bundle)
    await clock.advance(100)
    assert stream.rate_calls == [] and not session.ended.done()
    await session.stop()


@pytest.mark.parametrize("bundle", OTHER_OWN)
async def test_such_a_pause_before_start_returns_starts_nothing(bundle):
    session, stream, clock = await playing_session(stream_reporting((TV, "Playing"), (bundle, "Paused")))
    await clock.advance(100)
    assert stream.rate_calls == [] and not session.ended.done()
    await session.stop()


async def test_the_client_that_reported_playing_last_is_the_one_that_can_pause():
    session, stream, clock = await playing_session()
    report(stream, "Playing", OUR_BUNDLE_ID)
    report(stream, "Paused")
    await clock.advance(100)
    assert stream.rate_calls == []
    report(stream, "Paused", OUR_BUNDLE_ID)
    await clock.advance(30)
    assert stream.rate_calls == [1.0]
    await session.stop()


async def test_after_an_unnamed_playing_the_airplay_clients_pause_is_ours():
    stream = stream_reporting((None, "Playing"))
    session, stream, clock = await playing_session(stream)
    report(stream, "Paused")
    await clock.advance(30)
    assert stream.rate_calls == [1.0]
    await session.stop()


async def test_a_pause_older_than_an_unnamed_playing_is_not_replayed():
    session, stream, clock = await playing_session(stream_reporting((TV, "Paused"), (None, "Playing")))
    await clock.advance(100)
    assert stream.rate_calls == [] and not session.ended.done()
    await session.stop()
