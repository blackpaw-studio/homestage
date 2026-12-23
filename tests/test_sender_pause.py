"""A receiver that pauses mid-session: send play again once, then end the session. Fake clock."""

from __future__ import annotations

import asyncio
import logging

import pytest

from director.end_reason import EndReason
from tests.fakes import FakeStream
from tests.test_sender import start_watched

TV = "com.apple.TVAirPlay"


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


def stream_reporting(*states: str | None) -> FakeStream:
    """The receiver reports `states` before pyatv has told us playback started."""
    stream = FakeStream()

    async def play_url(url):
        from pyatv.protocols.raop.protocols.observer import PLAYBACK_OBSERVER

        stream.observer = obs = PLAYBACK_OBSERVER.get()
        await obs.before_play()
        obs.on_rate_control(stream.set_rate)
        for state in states:
            report(stream, state)
        obs.on_playing()
        await stream.finish

    stream.play_url = play_url
    return stream


async def test_a_pause_that_lands_before_start_returns_is_still_recovered():
    session, stream, clock = await playing_session(stream_reporting("Playing", "Paused", None))
    await clock.advance(30)
    assert stream.rate_calls == [1.0]
    await clock.advance(10)
    assert session.ended.result() == EndReason.STUCK_PAUSED
    await session.stop()


async def test_a_pause_already_over_when_start_returns_starts_nothing():
    session, stream, clock = await playing_session(stream_reporting("Playing", "Paused", "Playing"))
    await clock.advance(100)
    assert stream.rate_calls == [] and not session.ended.done()
    await session.stop()
