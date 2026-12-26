"""Director state machine (v3 reconciler): (state, event) → (state, actions), one row per rule."""

from dataclasses import replace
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
    Idle,
    Playing,
    ReportError,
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
    SwitchSource,
    show_end_reason,
    transition,
)

NOW = datetime(2026, 12, 5, 23, 0, tzinfo=timezone.utc)
RETRY = RetryConfig(count=3, delays_s=(15, 60, 180))
CTX = Context(now=NOW, retry=RETRY)
D = Desired("golden", "harbor", NOW - timedelta(minutes=10), NOW + timedelta(minutes=50))
D_EXTENDED = Desired("golden", "harbor", D.start, NOW + timedelta(minutes=80))
D_OTHER = Desired("sched", "sky", NOW, NOW + timedelta(minutes=30))
D_MANUAL = Desired(MANUAL, "sky", NOW, NOW + timedelta(minutes=60))
HALTED = Halted("pair-verify rejected")


def run(state, event, ctx=CTX):
    return transition(state, event, ctx)


ROWS = [
    # reconciliation
    (Idle(), DesiredChanged(None), Idle(), ()),
    (Idle(), DesiredChanged(D), Starting(D, 0), (StartSession(D),)),
    (Playing(D, 1), DesiredChanged(D_EXTENDED), Playing(D_EXTENDED, 1), ()),
    (Starting(D, 2), DesiredChanged(D_EXTENDED), Starting(D_EXTENDED, 2), ()),
    (Retrying(D, 1, NOW), DesiredChanged(D_EXTENDED), Retrying(D_EXTENDED, 1, NOW), ()),
    (Playing(D, 2), DesiredChanged(D_OTHER), Starting(D_OTHER, 0, True), (SwitchSource(D_OTHER),)),
    (Retrying(D, 2, NOW), DesiredChanged(D_OTHER), Starting(D_OTHER, 0), (StartSession(D_OTHER),)),
    (Playing(D, 0), DesiredChanged(None), Idle(), (StopSession(),)),
    (Starting(D, 0), DesiredChanged(None), Idle(), (StopSession(),)),
    (Retrying(D, 1, NOW), DesiredChanged(None), Idle(), ()),
    # start and session outcomes
    (Starting(D, 1), SessionStarted(), Playing(D, 1, NOW), ()),
    (Starting(D, 0), StartFailed(StartFailure.BUSY), Idle(), (StopSession(), Suppress(D))),
    (Starting(D, 0), StartFailed(StartFailure.RECEIVER_STOPPED), Idle(), (StopSession(), Suppress(D))),
    (Starting(D, 0), StartFailed(StartFailure.UNREACHABLE), Retrying(D, 1, NOW + timedelta(seconds=15)),
     (StopSession(), ScheduleRetry(15))),
    (Starting(D, 2), StartFailed(StartFailure.REMUX), Retrying(D, 3, NOW + timedelta(seconds=180)),
     (StopSession(), ScheduleRetry(180))),
    (Starting(D, 3), StartFailed(StartFailure.ERROR), Idle(), (StopSession(), Suppress(D))),
    (Playing(D, 0), SessionEnded(EndReason.RECEIVER_STOPPED), Idle(), (StopSession(), Suppress(D))),
    (Playing(D, 0), SessionEnded(EndReason.TAKEN_OVER), Idle(), (StopSession(), Suppress(D))),
    (Playing(D, 1), SessionEnded(EndReason.CONNECTION_LOST), Retrying(D, 2, NOW + timedelta(seconds=60)),
     (StopSession(), ScheduleRetry(60))),
    (Playing(D, 3), SessionEnded(EndReason.ERROR), Idle(), (StopSession(), Suppress(D))),
    (Retrying(D, 2, NOW), RetryDue(), Starting(D, 2), (StartSession(D),)),
    # commands
    (Playing(D, 0), Stop(), Idle(), (StopSession(), Suppress(D))),
    (Starting(D, 0), Stop(), Idle(), (StopSession(), Suppress(D))),
    (Retrying(D, 1, NOW), Stop(), Idle(), (StopSession(), Suppress(D))),
    (Idle(), Stop(), Idle(), ()),
    (Idle(), SkipToday(), Idle(), (SetSkip(),)),
    (Playing(D, 0), SkipToday(), Idle(), (StopSession(), SetSkip())),
    (Retrying(D, 1, NOW), SkipToday(), Idle(), (StopSession(), SetSkip())),
    # Play now (manual) is cleared, never suppressed
    (Playing(D_MANUAL, 0), Stop(), Idle(), (StopSession(), ClearManual())),
    (Playing(D_MANUAL, 0), SessionEnded(EndReason.RECEIVER_STOPPED), Idle(), (StopSession(), ClearManual())),
    (Starting(D_MANUAL, 3), StartFailed(StartFailure.UNREACHABLE), Idle(), (StopSession(), ClearManual())),
    (Playing(D_MANUAL, 0), SkipToday(), Idle(), (StopSession(), SetSkip(), ClearManual())),
    (Playing(D, 0), DesiredChanged(D_MANUAL), Starting(D_MANUAL, 0, True), (SwitchSource(D_MANUAL),)),
    # credentials halt everything, for good
    (Playing(D, 0), CredentialsRejected("pair-verify rejected"), HALTED,
     (StopSession(), ReportError("pair-verify rejected"))),
    (Starting(D, 0), CredentialsRejected("pair-verify rejected"), HALTED,
     (StopSession(), ReportError("pair-verify rejected"))),
    (HALTED, DesiredChanged(D), HALTED, ()),
    (HALTED, Stop(), HALTED, ()),
    (HALTED, SkipToday(), HALTED, ()),
]


@pytest.mark.parametrize(("state", "event", "expected", "actions"), ROWS)
def test_transition_table(state, event, expected, actions):
    assert run(state, event) == (expected, actions)


def test_a_show_playing_steadily_for_the_reset_time_gets_its_full_retry_budget_back():
    steady = Playing(D, 3, NOW - STEADY_PLAY)
    assert run(steady, SessionEnded(EndReason.CONNECTION_LOST)) == (
        Retrying(D, 1, NOW + timedelta(seconds=15)), (StopSession(), ScheduleRetry(15)))
    shaky = Playing(D, 3, NOW - STEADY_PLAY + timedelta(seconds=1))
    assert run(shaky, SessionEnded(EndReason.CONNECTION_LOST)) == (Idle(), (StopSession(), Suppress(D)))


def test_extending_a_playing_activation_keeps_its_steady_since():
    assert run(Playing(D, 1, NOW), DesiredChanged(D_EXTENDED)) == (Playing(D_EXTENDED, 1, NOW), ())


def test_retry_count_zero_suppresses_on_the_first_failure():
    ctx = Context(now=NOW, retry=RetryConfig(count=0, delays_s=(15,)))
    assert run(Starting(D, 0), StartFailed(StartFailure.UNREACHABLE), ctx) == (Idle(), (StopSession(), Suppress(D)))


@pytest.mark.parametrize(
    ("state", "event"),
    [
        (Idle(), SessionStarted()),
        (Idle(), RetryDue()),
        (Playing(D, 0), SessionStarted()),
        (Playing(D, 0), RetryDue()),
        (Retrying(D, 1, NOW), SessionEnded(EndReason.CONNECTION_LOST)),
    ],
)
def test_unrelated_events_are_no_ops(state, event):
    assert run(state, event) == (state, ())


@pytest.mark.parametrize(
    ("state", "event", "reason"),
    [
        (Playing(D, 0), SessionEnded(EndReason.TAKEN_OVER), EndReason.TAKEN_OVER),
        (Starting(D, 0), StartFailed(StartFailure.BUSY), EndReason.TAKEN_OVER),
        (Starting(D, 0), StartFailed(StartFailure.RECEIVER_STOPPED), EndReason.RECEIVER_STOPPED),
        (Starting(D, 0), StartFailed(StartFailure.REMUX), EndReason.CONNECTION_LOST),
        (Starting(D, 0), StartFailed(StartFailure.UNREACHABLE), EndReason.ERROR),
        (Playing(D, 0), DesiredChanged(None), EndReason.WINDOW_CLOSED),
        (Playing(D, 0), DesiredChanged(D_OTHER), EndReason.WINDOW_CLOSED),
        (Starting(D, 0), DesiredChanged(None), EndReason.WINDOW_CLOSED),
        (Playing(D, 0), Stop(), EndReason.STOPPED),
        (Retrying(D, 1, NOW), Stop(), EndReason.STOPPED),
    ],
)
def test_show_end_reason(state, event, reason):
    assert show_end_reason(state, event) is reason


@pytest.mark.parametrize(
    ("state", "event"),
    [
        (Playing(D, 0), DesiredChanged(D_EXTENDED)),  # same activation: nothing ended
        (Retrying(D, 1, NOW), DesiredChanged(None)),  # only a retry was pending
        (Idle(), Stop()),
        (Playing(D, 0), SkipToday()),
        (HALTED, SessionEnded(EndReason.ERROR)),
        (Playing(D, 0), CredentialsRejected("x")),
    ],
)
def test_events_that_end_no_show(state, event):
    assert show_end_reason(state, event) is None


# ---- receiver setup (wizard): Unconfigured and Suspended ------------------------------

from director.machine import ResumeReceiver, Suspend, Suspended, Unconfigured  # noqa: E402

SUSPEND_ROWS = [
    (Idle(), Suspended(Idle()), ()),
    (Starting(D, 1), Suspended(Idle()), (StopSession(),)),
    (Playing(D, 0), Suspended(Idle()), (StopSession(),)),
    (Retrying(D, 2, NOW), Suspended(Idle()), (StopSession(),)),
    (HALTED, Suspended(HALTED), ()),
    (Unconfigured(), Suspended(Unconfigured()), ()),
    (Suspended(HALTED), Suspended(HALTED), ()),
]


@pytest.mark.parametrize("state,after,actions", SUSPEND_ROWS)
def test_suspend_from_every_state(state, after, actions):
    assert run(state, Suspend()) == (after, actions)


@pytest.mark.parametrize("back", [Idle(), HALTED, Unconfigured()])
def test_resume_after_a_new_receiver_is_idle(back):
    assert run(Suspended(back), ResumeReceiver(reconfigured=True)) == (Idle(), ())


@pytest.mark.parametrize("back", [Idle(), HALTED, Unconfigured()])
def test_resume_without_a_new_receiver_goes_back(back):
    assert run(Suspended(back), ResumeReceiver(reconfigured=False)) == (back, ())


def test_halted_repair_then_abort_stays_halted_and_commit_is_idle():
    suspended, _ = run(HALTED, Suspend())
    assert run(suspended, ResumeReceiver(False))[0] == HALTED
    assert run(suspended, ResumeReceiver(True))[0] == Idle()


OTHER_EVENTS = [DesiredChanged(D), DesiredChanged(None), SessionStarted(), StartFailed(StartFailure.ERROR),
                SessionEnded(EndReason.ERROR), RetryDue(), Stop(), SkipToday(), CredentialsRejected("x")]


@pytest.mark.parametrize("state", [Unconfigured(), Suspended(Idle()), Suspended(HALTED)])
@pytest.mark.parametrize("event", OTHER_EVENTS)
def test_unconfigured_and_suspended_ignore_every_other_event(state, event):
    assert run(state, event) == (state, ())


@pytest.mark.parametrize("event", OTHER_EVENTS + [ResumeReceiver(True)])
def test_halted_accepts_only_suspend(event):
    assert run(HALTED, event) == (HALTED, ())


@pytest.mark.parametrize("state", [Idle(), Playing(D, 0), Unconfigured()])
def test_resume_outside_setup_is_ignored(state):
    assert run(state, ResumeReceiver(True)) == (state, ())


@pytest.mark.parametrize("back", [Idle(), HALTED])
def test_resume_after_the_old_receiver_was_lost_halts_with_the_reason(back):
    from director.machine import ReportError
    assert run(Suspended(back), ResumeReceiver(False, lost="receiver_restore_failed")) == (
        Halted("receiver_restore_failed"), (ReportError("receiver_restore_failed"),))


def test_resume_after_a_lost_restore_with_no_old_receiver_is_unconfigured():
    assert run(Suspended(Unconfigured()), ResumeReceiver(False, lost="receiver_restore_failed")) == (Unconfigured(), ())


# ---- rotation: slots on one source continue, slots on another switch ---------------------------

SLOT_A = Desired("a", "harbor", NOW - timedelta(minutes=10), NOW + timedelta(minutes=5), slot_start=NOW)
SLOT_B_SAME = Desired("b", "harbor", NOW - timedelta(minutes=3), NOW + timedelta(minutes=5),
                      slot_start=NOW + timedelta(minutes=5))
SLOT_B_OTHER = Desired("b", "sky", NOW - timedelta(minutes=3), NOW + timedelta(minutes=5),
                       slot_start=NOW + timedelta(minutes=5))


def test_a_slot_change_on_the_same_source_relabels_without_restarting_and_keeps_since():
    since = NOW - timedelta(minutes=4)
    assert run(Playing(SLOT_A, 1, since), DesiredChanged(SLOT_B_SAME)) == (Playing(SLOT_B_SAME, 1, since), ())


def test_a_slot_change_on_another_source_switches_inside_the_session():
    assert run(Playing(SLOT_A, 1, NOW), DesiredChanged(SLOT_B_OTHER)) == (
        Starting(SLOT_B_OTHER, 0, True), (SwitchSource(SLOT_B_OTHER),))


@pytest.mark.parametrize("state", [Starting(SLOT_A, 2), Retrying(SLOT_A, 2, NOW + timedelta(seconds=30))])
def test_a_continuing_slot_keeps_the_attempt_and_the_retry_due_time(state):
    new_state, actions = run(state, DesiredChanged(SLOT_B_SAME))
    assert actions == () and new_state == replace(state, desired=SLOT_B_SAME)


def test_going_from_a_plain_show_to_a_slot_of_the_same_rule_and_source_continues():
    plain = Desired("a", "harbor", SLOT_A.start, NOW + timedelta(minutes=50))
    assert run(Playing(plain, 0, NOW), DesiredChanged(SLOT_A)) == (Playing(SLOT_A, 0, NOW), ())
    assert run(Playing(SLOT_A, 0, NOW), DesiredChanged(plain)) == (Playing(plain, 0, NOW), ())


def test_two_plain_activations_on_one_source_still_restart_the_source():
    first = Desired("a", "harbor", NOW - timedelta(minutes=10), None)
    second = Desired("b", "harbor", NOW, None)
    assert run(Playing(first, 0, NOW), DesiredChanged(second)) == (
        Starting(second, 0, True), (SwitchSource(second),))


def test_a_continuing_slot_is_not_an_ended_show_but_a_source_change_is():
    assert show_end_reason(Playing(SLOT_A, 0, NOW), DesiredChanged(SLOT_B_SAME)) is None
    assert show_end_reason(Starting(SLOT_A, 0), DesiredChanged(SLOT_B_SAME)) is None
    assert show_end_reason(Playing(SLOT_A, 0, NOW), DesiredChanged(SLOT_B_OTHER)) is EndReason.WINDOW_CLOSED
    assert show_end_reason(Playing(SLOT_A, 0, NOW), DesiredChanged(None)) is EndReason.WINDOW_CLOSED


# ---- rotation: a cast-over, receiver stop or busy start dismisses the whole rotation ------------

ROTATING = replace(SLOT_A, rotation=RotationInfo(1, 2, "b", NOW + timedelta(minutes=5)))


@pytest.mark.parametrize("state, event", [
    (Playing(ROTATING, 0, NOW), Stop()),
    (Playing(ROTATING, 0, NOW), SessionEnded(EndReason.TAKEN_OVER)),
    (Playing(ROTATING, 0, NOW), SessionEnded(EndReason.RECEIVER_STOPPED)),
    (Starting(ROTATING, 0), StartFailed(StartFailure.BUSY)),
    (Starting(ROTATING, 0), StartFailed(StartFailure.RECEIVER_STOPPED)),
])
def test_a_rotating_show_stopped_or_taken_over_dismisses_the_whole_rotation(state, event):
    assert run(state, event) == (Idle(), (StopSession(), Suppress(ROTATING, whole_rotation=True)))


def test_exhausted_retries_dismiss_only_the_rotating_rule():
    _, actions = run(Starting(ROTATING, 3), StartFailed(StartFailure.UNREACHABLE))
    assert Suppress(ROTATING) in actions and Suppress(ROTATING, whole_rotation=True) not in actions


# ---- quick retries: only for a start the receiver accepted but never played -------------------

NOT_PLAYING = StartFailed(StartFailure.NOT_PLAYING)


def delays(events, retry=RETRY) -> list[float]:
    """The delay before each retry when successive starts fail with `events`; stops at a dismissal."""
    state, out, ctx = Starting(D, 0), [], Context(now=NOW, retry=retry)
    for event in events:
        state, _ = run(state, event, ctx)
        if not isinstance(state, Retrying):
            break
        out.append((state.due - NOW).total_seconds())
        state, _ = run(state, RetryDue(), ctx)
    return out


@pytest.mark.parametrize(
    ("count", "expected"),
    [(0, []), (1, [3]), (3, [3, 3, 10]), (4, [3, 3, 10, 30]),
     (10, [3, 3, 10, 30, 15, 60, 180, 180, 180, 180])],
)
def test_starts_that_never_play_retry_quickly_then_follow_delays_s_within_retry_count(count, expected):
    explicit = RetryConfig(count=count, delays_s=(15, 60, 180))
    assert delays([NOT_PLAYING] * 20, explicit) == expected


@pytest.mark.parametrize("kind", [StartFailure.UNREACHABLE, StartFailure.REGISTRATION, StartFailure.REMUX,
                                  StartFailure.ERROR])
def test_other_start_failures_never_retry_quickly(kind):
    assert delays([StartFailed(kind)] * 5) == [15, 60, 180]


def test_a_receiver_that_goes_unreachable_between_quick_retries_gets_the_configured_delays():
    unreachable = StartFailed(StartFailure.UNREACHABLE)
    retry = RetryConfig(count=6, delays_s=(15, 60, 180))
    assert delays([NOT_PLAYING, unreachable, unreachable, NOT_PLAYING, NOT_PLAYING, unreachable], retry) == [
        3, 15, 60, 3, 10, 180]


@pytest.mark.parametrize("kind", [StartFailure.BUSY, StartFailure.RECEIVER_STOPPED])
def test_a_busy_or_stopped_receiver_ends_the_quick_retries(kind):
    assert delays([NOT_PLAYING, StartFailed(kind)]) == [3]


def test_quick_retries_already_used_are_remembered_through_playing_until_the_steady_reset():
    state, _ = run(Starting(D, 2, quick=2), SessionStarted())
    dropped = SessionEnded(EndReason.CONNECTION_LOST)
    assert run(state, dropped)[0].due == NOW + timedelta(seconds=15)
    steady = replace(state, since=NOW - STEADY_PLAY)
    assert run(steady, dropped)[0] == Retrying(D, 1, NOW + timedelta(seconds=15))


def test_a_source_failure_in_an_open_session_never_retries_quickly_and_keeps_the_count():
    held, _ = run(Playing(D, 1, NOW, quick=1), SourceFailed("ffmpeg exited 1"))
    assert held == Retrying(D, 2, NOW + timedelta(seconds=15), True, quick=1)
    switching, _ = run(held, RetryDue())
    assert switching == Starting(D, 2, True, quick=1)
    assert run(switching, SourceReady())[0] == Playing(D, 2, NOW, quick=1)


def test_a_different_show_starts_with_its_quick_retries_unused():
    assert run(Retrying(D, 2, NOW, quick=2), DesiredChanged(D_OTHER))[0] == Starting(D_OTHER, 0)


def test_a_stuck_pause_gets_one_restart_even_with_no_retry_budget():
    ctx = Context(now=NOW, retry=RetryConfig(count=0, delays_s=(15,)))
    ended = SessionEnded(EndReason.STUCK_PAUSED)
    assert run(Playing(D, 0), ended, ctx) == (
        Retrying(D, 1, NOW + timedelta(seconds=15)), (StopSession(), ScheduleRetry(15)))
    assert run(Playing(D, 1), ended, ctx) == (Idle(), (StopSession(), Suppress(D)))


def test_stuck_pauses_back_off_like_drops_and_share_their_budget():
    ended = SessionEnded(EndReason.STUCK_PAUSED)
    assert run(Playing(D, 1), ended) == (
        Retrying(D, 2, NOW + timedelta(seconds=60)), (StopSession(), ScheduleRetry(60)))
    assert run(Playing(D, 3), ended) == (Idle(), (StopSession(), Suppress(D)))

