"""The machine with seamless switching on: one AirPlay session while something is desired; source
changes and source failures switch or hold inside it. Flag off, none of this is reachable."""

from datetime import datetime, timedelta, timezone

import pytest

from director.config import RetryConfig
from director.end_reason import EndReason
from director.evaluator import MANUAL, Desired, RotationInfo
from director.machine import (
    ClearManual,
    Context,
    CredentialsRejected,
    DesiredChanged,
    Halted,
    Held,
    HoldSource,
    Idle,
    Playing,
    ResumeReceiver,
    RetryDue,
    Retrying,
    STEADY_PLAY,
    ScheduleRetry,
    SessionEnded,
    SessionStarted,
    SetSkip,
    SkipToday,
    SourceFailed,
    SourceReady,
    StartFailed,
    StartFailure,
    StartSession,
    Starting,
    Stop,
    StopSession,
    Suppress,
    Suspend,
    Suspended,
    SwitchSource,
    Unconfigured,
    show_end_reason,
    transition,
)

NOW = datetime(2026, 12, 5, 23, 0, tzinfo=timezone.utc)
RETRY = RetryConfig(count=3, delays_s=(15, 60, 180))
CTX = Context(now=NOW, retry=RETRY, seamless=True)
OFF = Context(now=NOW, retry=RETRY)
D = Desired("golden", "harbor", NOW - timedelta(minutes=10), NOW + timedelta(minutes=50))
D_EXTENDED = Desired("golden", "harbor", D.start, NOW + timedelta(minutes=80))
D_OTHER = Desired("sched", "sky", NOW, NOW + timedelta(minutes=30))
D_SAME_SOURCE = Desired("other", "harbor", NOW, NOW + timedelta(minutes=30))
D_MANUAL = Desired(MANUAL, "sky", NOW, NOW + timedelta(minutes=60))
ROT_INFO = RotationInfo(index=1, count=2, next_rule_id="b", slot_end=NOW + timedelta(minutes=5))
D_ROT = Desired("a", "harbor", NOW - timedelta(hours=1), NOW + timedelta(hours=3), slot_start=NOW, rotation=ROT_INFO)
D_ROT_SKY = Desired("b", "sky", NOW - timedelta(hours=1), NOW + timedelta(hours=3), slot_start=NOW,
                    rotation=ROT_INFO)
DUE = NOW + timedelta(seconds=15)


def run(state, event, ctx=CTX):
    return transition(state, event, ctx)


OPEN_STATES = [Playing(D, 1, NOW), Starting(D, 1, True), Retrying(D, 1, DUE, True)]

# ---- switching inside the session ------------------------------------------------------------


@pytest.mark.parametrize("state", OPEN_STATES)
def test_a_different_source_in_an_open_session_is_a_switch(state):
    assert run(state, DesiredChanged(D_OTHER)) == (Starting(D_OTHER, 0, True), (SwitchSource(D_OTHER),))


def test_held_and_something_desired_switches_to_it():
    assert run(Held(), DesiredChanged(D_OTHER)) == (Starting(D_OTHER, 0, True), (SwitchSource(D_OTHER),))


def test_same_source_new_activation_outside_rotation_restarts_the_source_in_session():
    assert run(Playing(D, 2, NOW), DesiredChanged(D_SAME_SOURCE)) == (
        Starting(D_SAME_SOURCE, 0, True), (SwitchSource(D_SAME_SOURCE),))


@pytest.mark.parametrize("state", OPEN_STATES)
def test_same_activation_or_rotation_relabel_only_moves_the_label(state):
    assert run(state, DesiredChanged(D_EXTENDED)) == (state.__class__(**{**state.__dict__, "desired": D_EXTENDED}),
                                                     ())


def test_a_rotation_slot_on_the_same_source_relabels_without_a_switch():
    state, actions = run(Playing(D_ROT, 0, NOW), DesiredChanged(D_SAME_SOURCE))
    assert actions == () and state.desired == D_SAME_SOURCE


@pytest.mark.parametrize("state", [Starting(D, 0), Retrying(D, 1, DUE)])
def test_before_the_session_is_open_a_change_is_still_a_fresh_start(state):
    assert run(state, DesiredChanged(D_OTHER)) == (Starting(D_OTHER, 0), (StartSession(D_OTHER),))


def test_a_closed_retry_with_nothing_desired_ends_quietly():
    assert run(Retrying(D, 1, DUE), DesiredChanged(None)) == (Idle(), ())


@pytest.mark.parametrize("state", [*OPEN_STATES, Held()])
def test_nothing_desired_closes_an_open_session(state):
    assert run(state, DesiredChanged(None)) == (Idle(), (StopSession(),))


def test_a_switched_in_source_that_is_ready_is_playing_from_now():
    assert run(Starting(D_OTHER, 2, True), SourceReady()) == (Playing(D_OTHER, 2, NOW), ())


def test_a_fresh_session_still_plays_on_session_started():
    assert run(Starting(D, 0), SessionStarted()) == (Playing(D, 0, NOW), ())


def test_a_retry_due_inside_the_session_switches_the_source_back_in():
    assert run(Retrying(D, 2, DUE, True), RetryDue()) == (Starting(D, 2, True), (SwitchSource(D),))


def test_a_retry_due_after_the_session_closed_is_a_fresh_start():
    assert run(Retrying(D, 2, DUE), RetryDue()) == (Starting(D, 2), (StartSession(D),))


# ---- source failures keep the session (spec 3 and 4) -------------------------------------------


@pytest.mark.parametrize("state", [Playing(D, 0, NOW), Starting(D, 0, True)])
def test_a_source_failure_holds_and_retries_only_that_source(state):
    assert run(state, SourceFailed("ffmpeg exited 1")) == (
        Retrying(D, 1, DUE, True), (HoldSource(D), ScheduleRetry(15)))


def test_an_exhausted_source_is_dismissed_behind_the_hold_card():
    assert run(Starting(D, 3, True), SourceFailed("timeout")) == (
        Held(), (HoldSource(D), Suppress(D, whole_rotation=False)))


def test_an_exhausted_play_now_source_clears_play_now_behind_the_hold_card():
    assert run(Starting(D_MANUAL, 3, True), SourceFailed("timeout")) == (Held(), (HoldSource(D_MANUAL), ClearManual()))


def test_steady_play_earns_the_retry_budget_back_before_a_source_failure():
    state = Playing(D, 3, NOW - STEADY_PLAY)
    assert run(state, SourceFailed("stall")) == (Retrying(D, 1, DUE, True), (HoldSource(D), ScheduleRetry(15)))


def test_a_source_failure_before_the_session_is_open_is_ignored():
    assert run(Starting(D, 0), SourceFailed("late")) == (Starting(D, 0), ())


# ---- receiver-side ends: attributed to the desired current now (spec 5) ---------------------------


@pytest.mark.parametrize("reason", [EndReason.RECEIVER_STOPPED, EndReason.TAKEN_OVER])
@pytest.mark.parametrize("state", [Starting(D_ROT_SKY, 0, True), Retrying(D_ROT_SKY, 1, DUE, True)])
def test_a_receiver_end_mid_switch_dismisses_the_incoming_desired_and_its_rotation(state, reason):
    assert run(state, SessionEnded(reason)) == (Idle(), (StopSession(), Suppress(D_ROT_SKY, whole_rotation=True)))


def test_a_session_drop_mid_switch_is_a_fresh_session_retry():
    assert run(Starting(D, 0, True), SessionEnded(EndReason.CONNECTION_LOST)) == (
        Retrying(D, 1, DUE), (StopSession(), ScheduleRetry(15)))


def test_a_session_drop_while_holding_keeps_the_retry_but_closes_the_session():
    assert run(Retrying(D, 2, DUE, True), SessionEnded(EndReason.CONNECTION_LOST)) == (
        Retrying(D, 2, DUE), (StopSession(),))


@pytest.mark.parametrize("reason", list(EndReason))
def test_any_session_end_while_held_goes_idle(reason):
    assert run(Held(), SessionEnded(reason)) == (Idle(), (StopSession(),))


def test_stop_during_a_switch_dismisses_the_incoming_desired_and_the_whole_rotation():
    assert run(Starting(D_ROT_SKY, 0, True), Stop()) == (
        Idle(), (StopSession(), Suppress(D_ROT_SKY, whole_rotation=True)))


def test_a_cast_over_mid_switch_is_attributed_to_the_incoming_desired():
    assert run(Starting(D_OTHER, 0, True), SessionEnded(EndReason.TAKEN_OVER)) == (
        Idle(), (StopSession(), Suppress(D_OTHER, whole_rotation=False)))


# ---- commands from Held --------------------------------------------------------------------------


def test_stop_from_held_closes_the_session_with_nothing_to_dismiss():
    assert run(Held(), Stop()) == (Idle(), (StopSession(),))


def test_skip_today_from_held_closes_the_session_and_sets_the_skip():
    assert run(Held(), SkipToday()) == (Idle(), (StopSession(), SetSkip()))


def test_rejected_credentials_from_held_halt():
    assert run(Held(), CredentialsRejected("nope")) == (Halted("nope"), (StopSession(), _report("nope")))


def test_suspend_from_held_closes_the_session():
    assert run(Held(), Suspend()) == (Suspended(Idle()), (StopSession(),))


def _report(message):
    from director.machine import ReportError

    return ReportError(message)


# ---- dashboard classification --------------------------------------------------------------------


@pytest.mark.parametrize("state", [Playing(D, 0, NOW), Starting(D, 0, True)])
def test_a_source_failure_ends_the_show_as_connection_lost(state):
    assert show_end_reason(state, SourceFailed("x")) == EndReason.CONNECTION_LOST


def test_a_switch_ends_the_outgoing_show_as_window_closed():
    assert show_end_reason(Playing(D, 0, NOW), DesiredChanged(D_OTHER)) == EndReason.WINDOW_CLOSED


def test_held_ends_no_show():
    assert show_end_reason(Held(), DesiredChanged(None)) is None


# ---- flag off: nothing seamless is reachable --------------------------------------------------------

_DESIREDS = [D, D_EXTENDED, D_OTHER, D_SAME_SOURCE, D_MANUAL, D_ROT, D_ROT_SKY]
_ALL_STATES = [
    Idle(), Halted("x"), Unconfigured(), Suspended(Idle()), Held(),
    *[s for d in _DESIREDS for s in (Starting(d, 0), Starting(d, 3), Starting(d, 1, True), Playing(d, 0, NOW),
                                     Playing(d, 3, NOW - STEADY_PLAY), Retrying(d, 1, DUE),
                                     Retrying(d, 3, DUE, True))],
]
_ALL_EVENTS = [
    *[DesiredChanged(d) for d in (*_DESIREDS, None)], SessionStarted(), RetryDue(), Stop(), SkipToday(),
    CredentialsRejected("x"), Suspend(), ResumeReceiver(True), ResumeReceiver(False), ResumeReceiver(False, "lost"),
    SourceReady(), SourceFailed("x"), *[StartFailed(k) for k in StartFailure], *[SessionEnded(r) for r in EndReason],
]


def _seamless_only(state) -> bool:
    return isinstance(state, Held) or getattr(state, "session_open", False)


def test_flag_off_never_emits_a_switch_or_hold_nor_reaches_a_seamless_state():
    for state in _ALL_STATES:
        for event in _ALL_EVENTS:
            new, actions = transition(state, event, OFF)
            assert not any(isinstance(a, (SwitchSource, HoldSource)) for a in actions), (state, event)
            if not _seamless_only(state):
                assert not _seamless_only(new), (state, event, new)
