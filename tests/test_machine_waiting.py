"""The machine while something else, such as a call, has the HomeView: nothing new starts until it is released."""

from datetime import datetime, timedelta, timezone

import pytest

from director.config import RetryConfig
from director.end_reason import EndReason
from director.evaluator import MANUAL, Desired
from director.machine import (
    STEADY_PLAY,
    ClearManual,
    Context,
    DesiredChanged,
    Idle,
    Playing,
    Retrying,
    ScheduleRetry,
    SessionEnded,
    SessionHeld,
    SessionResumed,
    SetSkip,
    SkipToday,
    SourceFailed,
    SourceReady,
    StartSession,
    Starting,
    Stop,
    StopSession,
    Suppress,
    Suspend,
    Suspended,
    SwitchSource,
    TakeScreen,
    Waiting,
    show_end_reason,
    transition,
)

NOW = datetime(2026, 12, 5, 23, 0, tzinfo=timezone.utc)
CTX = Context(now=NOW, retry=RetryConfig(count=3, delays_s=(15, 60, 180)))
D = Desired("golden", "harbor", NOW - timedelta(minutes=10), NOW + timedelta(minutes=50))
D_LONGER = Desired("golden", "harbor", D.start, NOW + timedelta(minutes=80))
D_OTHER = Desired("sched", "sky", NOW, NOW + timedelta(minutes=30))
D_MANUAL = Desired(MANUAL, "sky", NOW, NOW + timedelta(minutes=60))
RELEASED = SessionEnded(EndReason.RELEASED)


def run(state, event, ctx=CTX):
    return transition(state, event, ctx)


# ---- into the wait ----------------------------------------------------------------


@pytest.mark.parametrize(
    "state, source_ready",
    [
        (Playing(D, 1, NOW, quick=1), True),
        (Starting(D, 1, True, quick=1), False),  # a switch was under way
        (Retrying(D, 1, NOW, True, quick=1), False),  # the hold card was on
    ],
)
def test_a_held_session_waits_whatever_it_was_doing(state, source_ready):
    assert run(state, SessionHeld()) == (Waiting(D, 1, 1, source_ready), ())


def test_a_show_that_had_played_steadily_keeps_its_fresh_retry_budget():
    assert run(Playing(D, 2, NOW - STEADY_PLAY, quick=2), SessionHeld())[0] == Waiting(D, 0, 0)


# ---- nothing starts while waiting ---------------------------------------------------


@pytest.mark.parametrize("event", [DesiredChanged(D_OTHER), DesiredChanged(None), DesiredChanged(D_LONGER)])
def test_a_change_of_show_waits(event):
    assert run(Waiting(D, 0), event) == (Waiting(D, 0), ())


def test_a_source_that_fails_or_arrives_is_noted_and_starts_nothing():
    failed, actions = run(Waiting(D, 0), SourceFailed("ffmpeg exited 1"))
    assert (failed, actions) == (Waiting(D, 0, source_ready=False), ())
    assert run(failed, SourceReady()) == (Waiting(D, 0), ())


# ---- playing again ------------------------------------------------------------------


def test_playing_again_carries_on_with_the_same_session():
    assert run(Waiting(D, 1, 1), SessionResumed()) == (Playing(D, 1, NOW, 1), ())


def test_playing_again_without_a_live_source_starts_it_again_in_the_session():
    assert run(Waiting(D, 1, 1, source_ready=False), SessionResumed()) == (
        Starting(D, 1, True, 1), (SwitchSource(D),))


# ---- released -----------------------------------------------------------------------


def test_a_release_closes_the_session_and_starts_the_same_show_at_once_with_no_retry_spent():
    waiting, actions = run(Waiting(D, 2, 1), RELEASED)
    assert actions == (StopSession(),)
    assert run(waiting, DesiredChanged(D_LONGER)) == (Starting(D_LONGER, 2, quick=1), (StartSession(D_LONGER),))


def test_a_release_starts_a_show_that_became_wanted_meanwhile_with_its_retries_unused():
    waiting, _ = run(Waiting(D, 2, 1), RELEASED)
    assert run(waiting, DesiredChanged(D_OTHER)) == (Starting(D_OTHER, 0), (StartSession(D_OTHER),))


def test_a_release_with_nothing_wanted_goes_idle():
    waiting, _ = run(Waiting(D, 0), RELEASED)
    assert run(waiting, DesiredChanged(None)) == (Idle(), ())


def test_play_now_takes_the_screen_without_waiting():
    waiting, actions = run(Waiting(D, 2), TakeScreen())
    assert actions == (StopSession(),)
    assert run(waiting, DesiredChanged(D_MANUAL)) == (Starting(D_MANUAL, 0), (StartSession(D_MANUAL),))


@pytest.mark.parametrize("state", [Idle(), Playing(D, 0), Starting(D, 0), Retrying(D, 1, NOW)])
def test_taking_the_screen_changes_nothing_unless_waiting(state):
    assert run(state, TakeScreen()) == (state, ())


# ---- other ends --------------------------------------------------------------------


@pytest.mark.parametrize("reason", [EndReason.RECEIVER_STOPPED, EndReason.TAKEN_OVER])
def test_the_receiver_closing_while_waiting_dismisses_the_show(reason):
    assert run(Waiting(D, 0), SessionEnded(reason)) == (Idle(), (StopSession(), Suppress(D)))


@pytest.mark.parametrize("reason", [EndReason.STUCK_PAUSED, EndReason.CONNECTION_LOST, EndReason.ERROR])
def test_a_failed_session_while_waiting_retries_with_the_usual_delay(reason):
    assert run(Waiting(D, 1), SessionEnded(reason)) == (
        Retrying(D, 2, NOW + timedelta(seconds=60)), (StopSession(), ScheduleRetry(60)))


def test_stop_ends_the_session_and_dismisses_the_show():
    assert run(Waiting(D, 0), Stop()) == (Idle(), (StopSession(), Suppress(D)))
    assert run(Waiting(D_MANUAL, 0), Stop()) == (Idle(), (StopSession(), ClearManual()))


def test_skip_today_and_the_setup_wizard_end_the_session():
    assert run(Waiting(D, 0), SkipToday()) == (Idle(), (StopSession(), SetSkip()))
    assert run(Waiting(D, 0), Suspend()) == (Suspended(Idle()), (StopSession(),))


# ---- dashboard classification --------------------------------------------------------


@pytest.mark.parametrize(
    "event, reason",
    [
        (RELEASED, EndReason.RELEASED),
        (Stop(), EndReason.STOPPED),
        (TakeScreen(), EndReason.WINDOW_CLOSED),
        (SourceFailed("x"), None),
        (DesiredChanged(None), None),
        (SessionResumed(), None),
    ],
)
def test_how_a_show_that_was_waiting_ended(event, reason):
    assert show_end_reason(Waiting(D, 0), event) == reason


def test_going_into_the_wait_ends_no_show():
    assert show_end_reason(Playing(D, 0, NOW), SessionHeld()) is None
