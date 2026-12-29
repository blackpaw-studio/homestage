"""A receiver that pauses mid-session: hold the session and keep asking for the screen, then end it with the
reason it was held for. The hold's own rules are in test_pause_recovery. Fake clock."""

from __future__ import annotations

import asyncio
import logging

import pytest

from director.end_reason import OUR_BUNDLE_ID, EndReason
from tests.fakes import LETS_GO, REFUSES, FakeAtv, FakeStream, settle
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


def watched(session) -> list[bool]:
    held: list[bool] = []
    session.watch_hold(held.append)
    return held


async def test_a_refused_session_is_held_and_ends_as_released_once_the_receiver_lets_go(caplog):
    caplog.set_level(logging.INFO)
    session, stream, clock = await playing_session()
    held = watched(session)
    stream.answers = REFUSES
    report(stream, "Paused")
    report(stream, None)  # the receiver sends one right after
    await clock.advance(14)
    assert stream.rate_calls == [] and held == []
    await clock.advance(60)
    assert held == [True] and stream.rate_calls == [1.0] * 12 and not session.ended.done()
    stream.answers = LETS_GO
    await clock.advance(8)
    assert session.ended.result() == EndReason.RELEASED and held == [True]
    assert "session ended: released" in caplog.text
    await session.stop()


async def test_a_receiver_that_answers_nothing_ends_the_session_as_stuck_after_40_s():
    session, stream, clock = await playing_session()
    report(stream, "Paused")
    await clock.advance(39)
    assert not session.ended.done()
    await clock.advance(1)
    assert session.ended.result() == EndReason.STUCK_PAUSED
    await session.stop()


async def test_playing_again_before_the_time_is_up_sends_nothing():
    session, stream, clock = await playing_session()
    held = watched(session)
    report(stream, "Paused")
    await clock.advance(14)
    report(stream, "Playing")
    await clock.advance(100)
    assert stream.rate_calls == [] and held == [] and not session.ended.done()
    await session.stop()


async def test_playing_after_a_probe_keeps_the_session():
    session, stream, clock = await playing_session()
    held = watched(session)
    stream.confirm_on_resend = True
    report(stream, "Paused")
    await clock.advance(100)
    assert stream.rate_calls == [1.0] and held == [True, False] and not session.ended.done()
    await session.stop()


async def test_playing_while_a_probe_is_in_flight_keeps_the_session_and_the_request():
    session, stream, clock = await playing_session()
    reply = asyncio.get_running_loop().create_future()
    answered = []

    async def slow_set_rate(rate):
        answered.append(await reply)
        return 200

    stream.observer.on_rate_control(slow_set_rate)
    report(stream, "Paused")
    await clock.advance(15)
    report(stream, "Playing")
    await clock.advance(1)
    reply.set_result("ok")
    await clock.advance(100)
    assert answered == ["ok"] and not session.ended.done()  # the request was not cancelled
    await session.stop()


async def test_stopping_while_a_probe_is_in_flight_leaves_the_request_to_finish():
    """Teardown uses the same connection: a dropped request would leave its late reply to the next one."""
    session, stream, clock = await playing_session()
    reply = asyncio.get_running_loop().create_future()
    answered = []

    async def slow_set_rate(rate):
        answered.append(await reply)
        return 200

    stream.observer.on_rate_control(slow_set_rate)
    report(stream, "Paused")
    await clock.advance(15)
    await session.stop()
    reply.set_result("ok")
    await clock.advance(100)
    assert answered == ["ok"] and session.ended.cancelled()


async def test_a_repeated_pause_report_does_not_restart_the_wait():
    session, stream, clock = await playing_session()
    report(stream, "Paused")
    await clock.advance(10)
    report(stream, "Paused")
    await clock.advance(5)
    assert stream.rate_calls == [1.0]
    await session.stop()


async def test_a_report_without_a_state_neither_starts_nor_resolves_nor_restarts_the_wait():
    session, stream, clock = await playing_session()
    report(stream, None)
    await clock.advance(60)
    assert stream.rate_calls == []
    report(stream, "Paused")
    await clock.advance(10)
    report(stream, None)
    await clock.advance(5)
    assert stream.rate_calls == [1.0]
    await clock.advance(20)
    report(stream, None)
    await clock.advance(5)
    assert session.ended.result() == EndReason.STUCK_PAUSED
    await session.stop()


@pytest.mark.parametrize("code", [404, 500])
async def test_a_refused_command_is_no_sign_of_release_and_its_code_is_logged(code, caplog):
    caplog.set_level(logging.INFO)
    session, stream, clock = await playing_session()
    stream.answers, stream.rate_code = LETS_GO, code
    report(stream, "Paused")
    await clock.advance(39)
    assert not session.ended.done()
    await clock.advance(1)
    assert session.ended.result() == EndReason.STUCK_PAUSED
    assert f"probe inconclusive (reply {code}), 0 s into the hold" in caplog.text
    await session.stop()


async def test_a_command_that_fails_still_ends_the_session():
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
    await clock.advance(3)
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
    await clock.advance(15)
    assert stream.rate_calls == [1.0]
    await clock.advance(25)
    assert session.ended.result() == EndReason.STUCK_PAUSED
    await session.stop()


async def test_a_pause_already_over_when_start_returns_starts_nothing():
    session, stream, clock = await playing_session(stream_reporting((TV, "Playing"), (TV, "Paused"), (TV, "Playing")))
    await clock.advance(100)
    assert stream.rate_calls == [] and not session.ended.done()
    await session.stop()


# ---- a session that ends or stops is never sent play --------------------------


@pytest.mark.parametrize("after", [10, 36, 38])
async def test_stop_during_recovery_sends_nothing_more(after):
    session, stream, clock = await playing_session()
    held = watched(session)
    stream.answers = REFUSES
    report(stream, "Paused")
    await clock.advance(after)
    sent = list(stream.rate_calls)
    await session.stop()
    await clock.advance(100)
    assert stream.rate_calls == sent and session.ended.cancelled() and False not in held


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


async def test_a_receiver_close_just_before_the_first_probe_is_due_sends_nothing():
    session, stream, clock = await playing_session()
    report(stream, "Paused")
    await clock.advance(14)
    stream.observer.on_channel_lost("control", None)  # its 3 s grace crosses the 15 s mark
    report(stream, "Paused")
    await clock.advance(100)
    assert stream.rate_calls == [] and session.ended.result() == EndReason.RECEIVER_STOPPED
    await session.stop()


@pytest.mark.parametrize("answers", [REFUSES, LETS_GO, ()])
async def test_a_receiver_close_while_held_keeps_its_reason_and_ends_the_probes(answers):
    session, stream, clock = await playing_session()
    held = watched(session)
    stream.answers = answers
    report(stream, "Paused")
    await clock.advance(21)  # inside the second probe's window, which would end a released hold
    stream.observer.on_channel_lost("event", None)
    await clock.advance(100)
    assert len(stream.rate_calls) == 2 and session.ended.result() == EndReason.RECEIVER_STOPPED
    assert held == [True]
    await session.stop()


async def test_a_take_over_while_held_keeps_its_reason():
    session, stream, clock = await playing_session()
    stream.answers = REFUSES
    report(stream, "Paused")
    await clock.advance(21)
    report(stream, "Playing", "com.google.ios.youtube")
    await clock.advance(100)
    assert len(stream.rate_calls) == 2 and session.ended.result() == EndReason.TAKEN_OVER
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
    await clock.advance(15)
    assert stream.rate_calls == [1.0]
    await session.stop()


async def test_after_an_unnamed_playing_the_airplay_clients_pause_is_ours():
    stream = stream_reporting((None, "Playing"))
    session, stream, clock = await playing_session(stream)
    report(stream, "Paused")
    await clock.advance(15)
    assert stream.rate_calls == [1.0]
    await session.stop()


async def test_a_pause_older_than_an_unnamed_playing_is_not_replayed():
    session, stream, clock = await playing_session(stream_reporting((TV, "Paused"), (None, "Playing")))
    await clock.advance(100)
    assert stream.rate_calls == [] and not session.ended.done()
    await session.stop()
