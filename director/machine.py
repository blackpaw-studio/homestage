"""Director state machine. Pure: transition(state, event, ctx) -> (state, actions).

v3 is a reconciler: the evaluator decides what should play (`Desired`) and the
runner feeds every change in as `DesiredChanged`. The machine turns that into
starts and stops, owns per-activation retries, and dismisses an activation
(`Suppress`, or `ClearManual` for Play now) when a person or the receiver ends it.
States, events and actions are frozen dataclasses; nothing here does I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import Enum
from typing import Union

from director.config import RetryConfig
from director.end_reason import EndReason
from director.evaluator import MANUAL, Desired

# ---- states -----------------------------------------------------------------


@dataclass(frozen=True)
class Idle:
    pass


@dataclass(frozen=True)
class Starting:
    desired: Desired
    attempt: int  # retries already used in this activation
    session_open: bool = False  # the AirPlay session is up and this is a source switch
    quick: int = 0  # how many of those retries were quick ones (QUICK_RETRY_DELAYS_S)


@dataclass(frozen=True)
class Playing:
    desired: Desired
    attempt: int
    since: datetime | None = None  # when this session reached Playing
    quick: int = 0


@dataclass(frozen=True)
class Retrying:
    desired: Desired
    attempt: int
    due: datetime
    session_open: bool = False  # the session stays up and the hold card is on
    quick: int = 0


@dataclass(frozen=True)
class Waiting:
    """The session is paused because something else, such as a call, has the HomeView. Nothing new starts until
    it is released. Unlike Held, which is about our hold card, this is about the screen."""

    desired: Desired
    attempt: int
    quick: int = 0
    source_ready: bool = True  # False: the session has no live source to carry on with
    released: bool = False  # Transient: the session is over, and the runner always follows with DesiredChanged


@dataclass(frozen=True)
class Held:
    """Transient: the session is up showing the hold card, and the source that
    failed was dismissed. The runner always follows with DesiredChanged, which switches to what is
    eligible or closes the session."""


@dataclass(frozen=True)
class Halted:
    reason: str


@dataclass(frozen=True)
class Unconfigured:
    """No receiver is set up: nothing plays until the setup wizard commits one."""


@dataclass(frozen=True)
class Suspended:
    """The setup wizard owns the receiver; `back` is where an abort returns to."""

    back: Union[Idle, Halted, Unconfigured]


State = Union[Idle, Starting, Playing, Retrying, Waiting, Held, Halted, Unconfigured, Suspended]
ACTIVE = (Starting, Playing, Retrying, Waiting)

# ---- events -----------------------------------------------------------------


class StartFailure(str, Enum):
    UNREACHABLE = "unreachable"
    REGISTRATION = "registration"
    REMUX = "remux"
    BUSY = "busy"  # another sender is playing: treated as taken_over
    NOT_PLAYING = "not_playing"  # accepted, but MR never reported Playing (retry)
    RECEIVER_STOPPED = "receiver_stopped"  # receiver closed it before play was confirmed
    ERROR = "error"


@dataclass(frozen=True)
class DesiredChanged:
    desired: Desired | None


@dataclass(frozen=True)
class SessionStarted:
    pass


@dataclass(frozen=True)
class StartFailed:
    kind: StartFailure


@dataclass(frozen=True)
class SessionEnded:
    reason: EndReason


@dataclass(frozen=True)
class SessionHeld:
    """The receiver keeps the session paused: something else has the screen."""


@dataclass(frozen=True)
class SessionResumed:
    """A held session plays again."""


@dataclass(frozen=True)
class TakeScreen:
    """A person asked for a show (Play now): stop waiting for the screen."""


@dataclass(frozen=True)
class RetryDue:
    pass


@dataclass(frozen=True)
class Stop:
    pass


@dataclass(frozen=True)
class SkipToday:
    pass


@dataclass(frozen=True)
class CredentialsRejected:
    detail: str


@dataclass(frozen=True)
class Suspend:
    """The setup wizard takes the receiver: stop playing and evaluate nothing."""


@dataclass(frozen=True)
class ResumeReceiver:
    """The setup wizard is done: with a new receiver (reconfigured) or the old one restored.

    `lost` is set when the old receiver could not be put back: there is then no receiver, so
    the director halts with that reason (or stays unconfigured if there never was one)."""

    reconfigured: bool
    lost: str | None = None


@dataclass(frozen=True)
class SourceReady:
    """The switched-in source is spliced into the live playlist."""


@dataclass(frozen=True)
class SourceFailed:
    """The switched-in source failed to get ready, or the live one failed mid-stream."""

    detail: str


Event = Union[DesiredChanged, SessionStarted, StartFailed, SessionEnded, SessionHeld, SessionResumed, TakeScreen,
              RetryDue, Stop, SkipToday, CredentialsRejected, Suspend, ResumeReceiver, SourceReady, SourceFailed]

# ---- actions ----------------------------------------------------------------


@dataclass(frozen=True)
class StartSession:
    desired: Desired


@dataclass(frozen=True)
class StopSession:
    pass


@dataclass(frozen=True)
class SwitchSource:
    """Start `desired`'s source and splice it into the open session once it is ready."""

    desired: Desired


@dataclass(frozen=True)
class HoldSource:
    """Splice in the hold card for `desired`'s source while it is retried (or dismissed)."""

    desired: Desired


@dataclass(frozen=True)
class ScheduleRetry:
    delay: float


@dataclass(frozen=True)
class Suppress:
    """Dismiss this rule activation until it would have ended. `whole_rotation` also dismisses every
    other rotate rule eligible now: someone took the screen, so rotation must not take it back."""

    desired: Desired
    whole_rotation: bool = False


@dataclass(frozen=True)
class ClearScreen:
    """Dismiss `desired`'s activation and every rule eligible now, whatever its mode: someone ended our show while
    something else has the HomeView, so nothing of ours may come up over it. Rules that become due later play."""

    desired: Desired


@dataclass(frozen=True)
class ClearManual:
    """End Play now (it is never suppressed)."""


@dataclass(frozen=True)
class SetSkip:
    """Suppress every rule until local midnight; Play now still works."""


@dataclass(frozen=True)
class ReportError:
    message: str


Action = Union[StartSession, StopSession, SwitchSource, HoldSource, ScheduleRetry, Suppress, ClearScreen, ClearManual,
               SetSkip, ReportError]


@dataclass(frozen=True)
class Context:
    """Facts the runner computes for a transition."""

    now: datetime
    retry: RetryConfig


Transition = tuple[State, tuple[Action, ...]]
# A session that plays this long without a hiccup earns its activation's full retry budget back,
# so drops hours apart in a long HA activation never add up to exhaustion.
STEADY_PLAY = timedelta(minutes=10)
# The receiver accepted the session but never played it: a fresh session usually works at once, so the
# first retries after that failure come quickly, whatever retry.delays_s says; then delays_s takes over
# from its beginning. They count towards retry.count. No other failure uses them, so an unreachable
# receiver is not hammered; a busy or taken-over one is not retried at all.
QUICK_RETRY_DELAYS_S = (3.0, 3.0, 10.0, 30.0)
_DISMISS_REASONS = (EndReason.RECEIVER_STOPPED, EndReason.TAKEN_OVER)
_DISMISS_START_FAILURES = (StartFailure.BUSY, StartFailure.RECEIVER_STOPPED)


def _dismissal(desired: Desired, taken_over: bool) -> Action:
    if desired.rule_id == MANUAL:
        return ClearManual()
    return Suppress(desired, whole_rotation=taken_over and desired.rotation is not None)


def _dismiss(desired: Desired, taken_over: bool = False) -> Transition:
    """Idle after dismissing `desired`; `taken_over` (a cast-over, receiver stop, busy start or HomeStage's own Stop) also
    dismisses the rest of a rotation."""
    return Idle(), (StopSession(), _dismissal(desired, taken_over))


def _clear_screen(state: Waiting) -> Transition:
    """Idle after someone ended the show while something else has the HomeView. A dismissal of the held show alone
    would let the next rule in line, or the one that replaced it meanwhile, start over what is on screen."""
    return Idle(), (StopSession(), ClearManual(), ClearScreen(state.desired))


def _steady_reset(state: Starting | Playing | Retrying | Waiting, ctx: Context,
                  ) -> Starting | Playing | Retrying | Waiting:
    if isinstance(state, Playing) and state.since is not None and ctx.now - state.since >= STEADY_PLAY:
        return replace(state, attempt=0, quick=0)
    return state


def _retry(state: Starting | Playing | Waiting, ctx: Context, quickly: bool = False, session_open: bool = False,
           ) -> tuple[Retrying, ScheduleRetry]:
    """The next retry: a quick one if asked for and any are left, else the next of retry.delays_s."""
    quickly = quickly and state.quick < len(QUICK_RETRY_DELAYS_S)
    delay = QUICK_RETRY_DELAYS_S[state.quick] if quickly else ctx.retry.delay_for(state.attempt - state.quick)
    due = ctx.now + timedelta(seconds=delay)
    return Retrying(state.desired, state.attempt + 1, due, session_open, state.quick + quickly), ScheduleRetry(delay)


def _retry_or_dismiss(state: Starting | Playing | Waiting, ctx: Context, reason: EndReason | None = None,
                      quickly: bool = False) -> Transition:
    state = _steady_reset(state, ctx)
    # A stuck pause is our session's failure to resume, so it gets one new session even with no retries.
    budget = max(ctx.retry.count, 1) if reason is EndReason.STUCK_PAUSED else ctx.retry.count
    if state.attempt >= budget:
        return _dismiss(state.desired)
    retrying, schedule = _retry(state, ctx, quickly)
    return retrying, (StopSession(), schedule)


def _hold_retry_or_dismiss(state: Starting | Playing, ctx: Context) -> Transition:
    """A source failed inside the session. The hold card goes on and only that source is
    retried; once its retries are spent it is dismissed and the runner moves on from Held."""
    state = _steady_reset(state, ctx)
    if state.attempt >= ctx.retry.count:
        return Held(), (HoldSource(state.desired), _dismissal(state.desired, taken_over=False))
    retrying, schedule = _retry(state, ctx, session_open=True)
    return retrying, (HoldSource(state.desired), schedule)


def session_open(state: State) -> bool:
    """Is the AirPlay session up with a source switch, a hold or playback in it?"""
    return isinstance(state, (Playing, Held)) or (isinstance(state, (Starting, Retrying)) and state.session_open)


def continues(old: Desired, new: Desired) -> bool:
    """A rotation slot change on one source: the session keeps playing and only its label moves.
    Two plain activations on one source still restart, as before rotation existed."""
    return old.source_id == new.source_id and (old.slot_start is not None or new.slot_start is not None)


def _reconcile_open(state: State, desired: Desired | None) -> Transition:
    if desired is None:
        return Idle(), (StopSession(),)
    if isinstance(state, ACTIVE) and (desired.key == state.desired.key or continues(state.desired, desired)):
        return replace(state, desired=desired), ()
    return Starting(desired, 0, True), (SwitchSource(desired),)


def _reconcile_waiting(state: Waiting, desired: Desired | None) -> Transition:
    if not state.released:
        return state, ()  # whatever changed is decided at the release
    if desired is None:
        return Idle(), ()
    same = desired.key == state.desired.key or continues(state.desired, desired)
    attempt, quick = (state.attempt, state.quick) if same else (0, 0)
    return Starting(desired, attempt, quick=quick), (StartSession(desired),)


def _reconcile(state: State, desired: Desired | None, ctx: Context) -> Transition:
    if isinstance(state, Waiting):
        return _reconcile_waiting(state, desired)
    if session_open(state):
        return _reconcile_open(state, desired)
    if not isinstance(state, ACTIVE):
        return (Starting(desired, 0), (StartSession(desired),)) if desired is not None else (state, ())
    if desired is None:
        return Idle(), (() if isinstance(state, Retrying) else (StopSession(),))
    if desired.key == state.desired.key or continues(state.desired, desired):
        return replace(state, desired=desired), ()
    return Starting(desired, 0), (StartSession(desired),)  # StartSession tears the old one down first


def _on_active(state: Starting | Playing | Retrying, event: Event, ctx: Context) -> Transition:
    match state, event:
        case Starting(), SessionStarted():
            return Playing(state.desired, state.attempt, ctx.now, state.quick), ()
        case Starting(), StartFailed(kind=kind) if kind in _DISMISS_START_FAILURES:
            return _dismiss(state.desired, taken_over=True)
        case Starting(), StartFailed(kind=kind):
            return _retry_or_dismiss(state, ctx, quickly=kind is StartFailure.NOT_PLAYING)
        case Playing(), SessionEnded(reason=reason) if reason in _DISMISS_REASONS:
            return _dismiss(state.desired, taken_over=True)
        case Playing(), SessionEnded(reason=reason):
            return _retry_or_dismiss(state, ctx, reason)
        case Retrying(), RetryDue():
            return Starting(state.desired, state.attempt, quick=state.quick), (StartSession(state.desired),)
    return state, ()


def _on_open(state: Starting | Playing | Retrying, event: Event, ctx: Context) -> Transition | None:
    """Transitions of an open session; None falls through to the shared ones."""
    match state, event:
        case _, SessionHeld():
            rested = _steady_reset(state, ctx)
            return Waiting(state.desired, rested.attempt, rested.quick, isinstance(state, Playing)), ()
        case Starting(), SourceReady():
            return Playing(state.desired, state.attempt, ctx.now, state.quick), ()
        case (Starting() | Playing()), SourceFailed():
            return _hold_retry_or_dismiss(state, ctx)
        case Retrying(), RetryDue():
            return Starting(state.desired, state.attempt, True, state.quick), (SwitchSource(state.desired),)
        case (Starting() | Retrying()), SessionEnded(reason=reason) if reason in _DISMISS_REASONS:
            # Attributed to the desired current now: an incoming switch, or the source being held.
            return _dismiss(state.desired, taken_over=True)
        case Starting(), SessionEnded(reason=reason):
            return _retry_or_dismiss(state, ctx, reason)
        case Retrying(), SessionEnded():
            return replace(state, session_open=False), (StopSession(),)
    return None


def _on_waiting(state: Waiting, event: Event, ctx: Context) -> Transition:
    """A source that fails while waiting is not retried or covered by the hold card: nobody sees the session,
    and running out of retries would end it and start another over whatever has the screen."""
    match event:
        case SessionResumed() if state.source_ready:
            return Playing(state.desired, state.attempt, ctx.now, state.quick), ()
        case SessionResumed():
            return Starting(state.desired, state.attempt, True, state.quick), (SwitchSource(state.desired),)
        case TakeScreen() | SessionEnded(reason=EndReason.RELEASED):
            return replace(state, released=True), (StopSession(),)
        case SessionEnded(reason=reason) if reason in _DISMISS_REASONS:
            return _clear_screen(state)
        case SessionEnded(reason=reason):
            return _retry_or_dismiss(state, ctx, reason)
        case SourceReady():
            return replace(state, source_ready=True), ()
        case SourceFailed():
            return replace(state, source_ready=False), ()
    return state, ()


def _on_held(event: Event) -> Transition:
    match event:
        case SessionEnded() | Stop():
            return Idle(), (StopSession(),)
    return Held(), ()


def _on_setup(state: State, event: Suspend | ResumeReceiver) -> Transition:
    match state, event:
        case Suspended(), ResumeReceiver(reconfigured=True):
            return Idle(), ()
        case Suspended(back=Unconfigured()), ResumeReceiver(lost=str()):
            return Unconfigured(), ()
        case Suspended(), ResumeReceiver(lost=str(lost)):
            return Halted(lost), (ReportError(lost),)
        case Suspended(back=back), ResumeReceiver():
            return back, ()
        case Suspended(), Suspend():
            return state, ()
        case (Idle() | Halted() | Unconfigured()), Suspend():
            return Suspended(state), ()
        case _, Suspend():  # an active show: stop it; afterwards there is nothing to go back to
            return Suspended(Idle()), (StopSession(),)
    return state, ()


def transition(state: State, event: Event, ctx: Context) -> Transition:
    """Next state and the actions to run. Unhandled (state, event) pairs are no-ops.

    Halted, Unconfigured and Suspended only leave through the setup wizard (Suspend, then
    ResumeReceiver); every other event is ignored there.
    """
    if isinstance(event, (Suspend, ResumeReceiver)):
        return _on_setup(state, event)
    if isinstance(state, (Halted, Unconfigured, Suspended)):
        return state, ()
    match event:
        case CredentialsRejected(detail=detail):
            return Halted(detail), (StopSession(), ReportError(detail))
        case DesiredChanged(desired=desired):
            return _reconcile(state, desired, ctx)
        case SkipToday() if isinstance(state, ACTIVE):
            manual = (ClearManual(),) if state.desired.rule_id == MANUAL else ()
            return Idle(), (StopSession(), SetSkip(), *manual)
        case SkipToday() if isinstance(state, Held):
            return Idle(), (StopSession(), SetSkip())
        case SkipToday():
            return Idle(), (SetSkip(),)
        case Stop() if isinstance(state, Waiting):
            return _clear_screen(state)
        case Stop() if isinstance(state, ACTIVE):
            return _dismiss(state.desired, taken_over=True)
    if isinstance(state, Held):
        return _on_held(event)
    if isinstance(state, Waiting):
        return _on_waiting(state, event, ctx)
    if isinstance(state, ACTIVE):
        if session_open(state):
            opened = _on_open(state, event, ctx)
            if opened is not None:
                return opened
        return _on_active(state, event, ctx)
    return state, ()


# ---- dashboard classification ---------------------------------------------------

_START_FAILURE_REASONS = {
    StartFailure.BUSY: EndReason.TAKEN_OVER,
    StartFailure.RECEIVER_STOPPED: EndReason.RECEIVER_STOPPED,
    StartFailure.REMUX: EndReason.CONNECTION_LOST,
}


def show_end_reason(state: State, event: Event) -> EndReason | None:
    """How the attempt ended, if this event ended one (a session, a start, or a stop). Pure.

    Halting on rejected credentials is not an end; neither is a change that only extends
    the activation, nor the window closing while only a retry was pending. A preempting
    rule ends the old show as window_closed.
    """
    if isinstance(state, (Halted, Unconfigured, Suspended)):
        return None
    match event:
        case SessionEnded(reason=reason):
            return reason
        case StartFailed(kind=kind):
            return _START_FAILURE_REASONS.get(kind, EndReason.ERROR)
        case SourceFailed() if isinstance(state, Playing) or (isinstance(state, Starting) and state.session_open):
            return EndReason.CONNECTION_LOST
        case DesiredChanged(desired=desired) if isinstance(state, (Starting, Playing)):
            if desired is None or not (desired.key == state.desired.key or continues(state.desired, desired)):
                return EndReason.WINDOW_CLOSED
        case TakeScreen() if isinstance(state, Waiting):
            return EndReason.WINDOW_CLOSED
        case Stop() if isinstance(state, ACTIVE):
            return EndReason.STOPPED
    return None
