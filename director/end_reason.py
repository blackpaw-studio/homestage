"""Why a playback session ended: signal parsing and classification. Pure.

Mapping per spec "Detecting dismissal vs drop (revised 2026-12-05)": any
receiver-side connection close counts as receiver_stopped unless our source
failed within SOURCE_GRACE_S of it; only our-side failures are connection_lost.
"""

from __future__ import annotations

import plistlib
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Union


class EndReason(str, Enum):
    RECEIVER_STOPPED = "receiver_stopped"
    TAKEN_OVER = "taken_over"
    CONNECTION_LOST = "connection_lost"
    ERROR = "error"
    # Not classified from receiver signals: the director ended the show itself.
    WINDOW_CLOSED = "window_closed"
    STOPPED = "stopped"
    # Not classified either: the sender ends a session whose pause did not recover, or one that was
    # paused behind something else, such as a call, once the HomeView is free again.
    STUCK_PAUSED = "stuck_paused"
    RELEASED = "released"


OUR_BUNDLE_ID = "studio.blackpaw.leo"
# Clients the receiver reports when nothing else is playing (seen in mr-dryrun.log).
AIRPLAY_BUNDLE_ID = "com.apple.TVAirPlay"  # the client real sessions report as playing
IDLE_BUNDLE_IDS = frozenset({AIRPLAY_BUNDLE_ID, "com.apple.airplayd"})
# A foreign client seen this long before a socket loss/stop still means takeover.
TAKEOVER_GRACE_S = 3.0
# A source failure this close to a receiver-side close means the failure was ours.
SOURCE_GRACE_S = 3.0
_STOPPED_STATES = frozenset({"stopped"})
_PLAYING_STATE = "Playing"  # MR client state as reported on the data channel


@dataclass(frozen=True)
class ReceiverState:
    """playbackState command on the event channel."""

    rate: float | None
    state: str | None
    at: float = 0.0


@dataclass(frozen=True)
class MrNowPlaying:
    """A now-playing client/state report on the MediaRemote data channel."""

    bundle_id: str | None
    state: str | None
    at: float = 0.0


@dataclass(frozen=True)
class TransportLost:
    channel: str  # "event", "mr" or "control"
    at: float = 0.0


@dataclass(frozen=True)
class SourceFailed:
    """Our source failed. `terminal=False` (seamless switching) records it for classification
    without ending the session: the director splices in a hold card instead."""

    detail: str = ""
    at: float = 0.0
    terminal: bool = True


@dataclass(frozen=True)
class Notification:
    """A benign event-channel message (buffering, metadata, timing peers...)."""

    name: str
    at: float = 0.0


@dataclass(frozen=True)
class Unknown:
    detail: str
    at: float = 0.0


Signal = Union[ReceiverState, MrNowPlaying, TransportLost, SourceFailed, Notification, Unknown]


def parse_event_body(body: bytes, at: float = 0.0) -> Signal:
    """Decode one event-channel request body (bplist with nested params.data bplist)."""
    try:
        outer = plistlib.loads(body)
        if not isinstance(outer, dict):
            return Unknown("event body is not a dict", at)
        if "params" not in outer:
            return Notification(str(outer.get("type", "unknown")), at)
        inner = plistlib.loads(outer["params"]["data"])
    except Exception as exc:  # noqa: BLE001 - any malformed body is just Unknown
        return Unknown(f"undecodable event body: {type(exc).__name__}", at)
    if not isinstance(inner, dict):
        return Unknown("event data is not a dict", at)
    if inner.get("type") == "playbackState":
        params = inner.get("params") if isinstance(inner.get("params"), dict) else {}
        rate = params.get("rate")
        return ReceiverState(float(rate) if isinstance(rate, (int, float)) else None, inner.get("name"), at)
    return Notification(str(inner.get("name") or inner.get("type") or "unknown"), at)


def _is_foreign_client(signal: Signal) -> bool:
    return (
        isinstance(signal, MrNowPlaying)
        and signal.bundle_id is not None
        and signal.bundle_id != OUR_BUNDLE_ID
        and signal.bundle_id not in IDLE_BUNDLE_IDS
    )


def _is_foreign(signal: Signal) -> bool:
    """Takeover evidence: another sender's client reports Playing. A foreign client that is
    Stopped, Paused or reports no state (the receiver's own Music app idling, its content-item
    updates) is not another sender starting to play."""
    return _is_foreign_client(signal) and signal.state == _PLAYING_STATE


def _receiver_stopped(signal: Signal) -> bool:
    return isinstance(signal, ReceiverState) and (signal.rate == 0 or signal.state in _STOPPED_STATES)


def is_terminal(signal: Signal) -> bool:
    """Does this signal end our session?"""
    return (
        _receiver_stopped(signal)
        or _is_foreign(signal)
        or isinstance(signal, TransportLost)
        or (isinstance(signal, SourceFailed) and signal.terminal)
    )


def classify(signals: Sequence[Signal]) -> EndReason:
    """Classify a session end; the last signal is the one that ended it."""
    if not signals:
        return EndReason.ERROR
    trigger = signals[-1]
    if _is_foreign(trigger):
        return EndReason.TAKEN_OVER
    recent_takeover = any(_is_foreign(s) and trigger.at - s.at <= TAKEOVER_GRACE_S for s in signals[:-1])
    if _receiver_stopped(trigger):
        return EndReason.TAKEN_OVER if recent_takeover else EndReason.RECEIVER_STOPPED
    if isinstance(trigger, TransportLost):
        # Revised after device checks: dismissal and phone takeover both just close
        # our connections. A receiver-side close is receiver_stopped unless our
        # source failed around the same time.
        if recent_takeover:
            return EndReason.TAKEN_OVER
        recent_source_failure = any(
            isinstance(s, SourceFailed) and trigger.at - s.at <= SOURCE_GRACE_S for s in signals[:-1]
        )
        return EndReason.CONNECTION_LOST if recent_source_failure else EndReason.RECEIVER_STOPPED
    if isinstance(trigger, SourceFailed):
        return EndReason.CONNECTION_LOST
    return EndReason.ERROR


def _playing_client(signals: Sequence[Signal]) -> str:
    """The client that last reported our session Playing; the AirPlay client if it gave no name."""
    named = next((s.bundle_id for s in reversed(signals) if is_play_confirmation(s)), None)
    return named or AIRPLAY_BUNDLE_ID


def is_pause_report(signal: Signal, signals: Sequence[Signal]) -> bool:
    """The client that was playing reports Paused. Another client's pause, even an idle one of
    ours, says nothing about our session."""
    return (
        isinstance(signal, MrNowPlaying)
        and signal.state == "Paused"
        and signal.bundle_id == _playing_client(signals)
    )


def paused_at_last_report(signals: Sequence[Signal]) -> bool:
    """Has the playing client reported Paused since the last Playing?"""
    client = _playing_client(signals)
    stated = (s for s in reversed(signals) if is_play_confirmation(s)
              or (isinstance(s, MrNowPlaying) and s.state is not None and s.bundle_id == client))
    last = next(stated, None)
    return last is not None and is_pause_report(last, signals)


def is_play_confirmation(signal: Signal) -> bool:
    """The receiver reports our session's player (not another sender) as Playing."""
    return isinstance(signal, MrNowPlaying) and signal.state == "Playing" and not _is_foreign(signal)


def is_busy(signals: Sequence[Signal]) -> bool:
    """Busy check: another sender's client is reported in state Playing."""
    return any(_is_foreign(s) for s in signals)
