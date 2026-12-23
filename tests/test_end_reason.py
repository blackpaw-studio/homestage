"""Event parsing and end-reason classification."""

import json
import plistlib
from pathlib import Path

import pytest

from director.end_reason import (
    OUR_BUNDLE_ID,
    TAKEOVER_GRACE_S,
    EndReason,
    SOURCE_GRACE_S,
    MrNowPlaying,
    Notification,
    ReceiverState,
    SourceFailed,
    TransportLost,
    Unknown,
    classify,
    is_busy,
    is_pause_report,
    is_terminal,
    parse_event_body,
)

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> bytes:
    return (FIXTURES / f"{name}.bplist").read_bytes()


def synthetic_body(inner: dict) -> bytes:
    """An event body shaped like the captured ones (no real capture exists yet)."""
    data = plistlib.dumps(inner, fmt=plistlib.FMT_BINARY)
    return plistlib.dumps({"params": {"data": data}}, fmt=plistlib.FMT_BINARY)


def mr_dryrun() -> list[MrNowPlaying]:
    rows = json.loads((FIXTURES / "mr_dryrun_signals.json").read_text())["messages"]
    return [MrNowPlaying(r["bundle_id"], r["state"]) for r in rows if r["bundle_id"]]


# ---- parsing real captures ----------------------------------------------------


def test_parse_loading():
    assert parse_event_body(fixture("event_playback_loading")) == ReceiverState(rate=None, state="loading")


def test_parse_playing_carries_rate():
    assert parse_event_body(fixture("event_playback_playing")) == ReceiverState(rate=1.0, state="playing")


@pytest.mark.parametrize(
    "name, note",
    [
        ("event_ready_to_play", "readyToPlay"),
        ("event_time_jumped", "timeJumped"),
        ("event_current_item_changed", "currentItemChanged"),
        ("event_loaded_time_ranges", "loadedTimeRangesChanged"),
    ],
)
def test_parse_notifications(name, note):
    assert parse_event_body(fixture(name)) == Notification(note)


def test_parse_non_playback_command_is_a_notification():
    assert parse_event_body(fixture("event_timing_peer_info")) == Notification("updateTimingPeerInfo")


@pytest.mark.parametrize("body", [b"", b"garbage", plistlib.dumps([1, 2], fmt=plistlib.FMT_BINARY)])
def test_parse_garbage_is_unknown(body):
    assert isinstance(parse_event_body(body), Unknown)


def test_captured_signals_during_normal_play_are_not_terminal():
    names = [p.stem for p in FIXTURES.glob("event_*.bplist")]
    signals = [parse_event_body(fixture(n)) for n in names] + mr_dryrun()
    assert not any(is_terminal(s) for s in signals)


# ---- classification -------------------------------------------------------------


@pytest.mark.parametrize(
    "signal",
    [
        ReceiverState(rate=0.0, state="paused"),
        ReceiverState(rate=None, state="stopped"),
        parse_event_body(synthetic_body({"type": "playbackState", "name": "stopped"})),
        parse_event_body(synthetic_body({"type": "playbackState", "name": "paused", "params": {"rate": 0.0}})),
    ],
)
def test_receiver_stop_or_rate_zero_is_receiver_stopped(signal):
    assert is_terminal(signal)
    assert classify([ReceiverState(1.0, "playing"), signal]) == EndReason.RECEIVER_STOPPED


def test_foreign_client_playing_is_taken_over():
    signal = MrNowPlaying("com.google.ios.youtube", "Playing")
    assert is_terminal(signal)
    assert classify(mr_dryrun() + [signal]) == EndReason.TAKEN_OVER


@pytest.mark.parametrize("state", ["Stopped", "Paused", None])
def test_foreign_client_not_playing_is_not_taken_over(state):
    """Prod: the receiver's own Music app reported Stopped while a movie played on the
    Apple TV; nobody cast. Only a foreign client that is Playing is a takeover."""
    assert not is_terminal(MrNowPlaying("com.apple.sonic.music", state))


def test_foreign_stopped_report_with_content_item_updates_does_not_end_session():
    """Replays the prod SET_STATE(Stopped) + UPDATE_CONTENT_ITEM(+ARTWORK) sequence."""
    signals = [MrNowPlaying("com.apple.TVAirPlay", "Playing", at=1.0),
               MrNowPlaying("com.apple.sonic.music", "Stopped", at=50.0),
               MrNowPlaying("com.apple.sonic.music", None, at=50.0),
               MrNowPlaying("com.apple.sonic.music", None, at=50.1)]
    assert not any(is_terminal(s) for s in signals)


def test_foreign_not_playing_before_socket_loss_is_receiver_stopped():
    signals = [MrNowPlaying("com.apple.sonic.music", "Stopped", at=10.0), TransportLost("event", at=10.5)]
    assert classify(signals) == EndReason.RECEIVER_STOPPED


@pytest.mark.parametrize("bundle", ["studio.blackpaw.leo", "com.apple.TVAirPlay", "com.apple.airplayd", None])
def test_own_or_idle_client_is_not_takeover(bundle):
    assert not is_terminal(MrNowPlaying(bundle, "Playing"))


def test_takeover_evidence_just_before_socket_loss_is_taken_over():
    signals = [MrNowPlaying("com.google.ios.youtube", "Playing", at=10.0),
               TransportLost("event", at=10.0 + TAKEOVER_GRACE_S)]
    assert classify(signals) == EndReason.TAKEN_OVER


def test_stale_takeover_evidence_before_socket_loss_is_receiver_stopped():
    signals = [MrNowPlaying("com.google.ios.youtube", "Playing", at=10.0),
               TransportLost("event", at=10.0 + TAKEOVER_GRACE_S + 0.5)]
    assert classify(signals) == EndReason.RECEIVER_STOPPED


def test_takeover_evidence_just_before_receiver_stop_is_taken_over():
    signals = [MrNowPlaying("com.apple.Music", "Playing", at=5.0), ReceiverState(None, "stopped", at=5.5)]
    assert classify(signals) == EndReason.TAKEN_OVER


@pytest.mark.parametrize("channel", ["control", "event", "mr"])
def test_receiver_side_close_alone_is_receiver_stopped(channel):
    """Device checks: dismissal and phone takeover both just close our connections."""
    trigger = TransportLost(channel)
    assert is_terminal(trigger)
    assert classify(mr_dryrun() + [trigger]) == EndReason.RECEIVER_STOPPED


def test_source_failure_alone_is_connection_lost():
    trigger = SourceFailed("ffmpeg exited 1")
    assert is_terminal(trigger)
    assert classify(mr_dryrun() + [trigger]) == EndReason.CONNECTION_LOST


def test_source_failure_just_before_receiver_close_wins():
    signals = [SourceFailed("stall", at=10.0), TransportLost("control", at=10.0 + SOURCE_GRACE_S)]
    assert classify(signals) == EndReason.CONNECTION_LOST


def test_source_failure_just_after_receiver_close_wins():
    signals = [TransportLost("event", at=10.0), SourceFailed("ffmpeg exited 1", at=11.0)]
    assert classify(signals) == EndReason.CONNECTION_LOST


def test_stale_source_failure_before_receiver_close_is_receiver_stopped():
    signals = [SourceFailed("old", at=10.0), TransportLost("control", at=10.0 + SOURCE_GRACE_S + 0.5)]
    assert classify(signals) == EndReason.RECEIVER_STOPPED


@pytest.mark.parametrize("signals", [[], [Unknown("boom")], [ReceiverState(1.0, "playing")], [Notification("x")]])
def test_anything_else_is_error(signals):
    assert classify(signals) == EndReason.ERROR


# ---- busy check --------------------------------------------------------------------


def test_idle_receiver_from_dry_run_is_not_busy():
    assert not is_busy(mr_dryrun())


def test_foreign_client_playing_is_busy():
    assert is_busy(mr_dryrun() + [MrNowPlaying("com.google.ios.youtube", "Playing")])


@pytest.mark.parametrize("state", ["Paused", None, "Stopped"])
def test_foreign_client_not_playing_is_not_busy(state):
    assert not is_busy([MrNowPlaying("com.google.ios.youtube", state)])


def test_idle_airplay_client_playing_is_not_busy():
    assert not is_busy([MrNowPlaying("com.apple.TVAirPlay", "Playing")])


# ---- non-terminal source failures (seamless switching) ---------------------------------------


def test_a_non_terminal_source_failure_does_not_end_the_session():
    assert not is_terminal(SourceFailed("ffmpeg exited 1", terminal=False))
    assert is_terminal(SourceFailed("ffmpeg exited 1"))


def test_a_receiver_close_just_after_a_non_terminal_source_failure_is_still_ours():
    signals = [SourceFailed("ffmpeg exited 1", at=0.0, terminal=False), TransportLost("event", at=1.0)]
    assert classify(signals) == EndReason.CONNECTION_LOST


def test_a_receiver_close_long_after_a_non_terminal_source_failure_is_receiver_stopped():
    signals = [SourceFailed("ffmpeg exited 1", at=0.0, terminal=False), TransportLost("event", at=10.0)]
    assert classify(signals) == EndReason.RECEIVER_STOPPED


# ---- pause reports ------------------------------------------------------------


@pytest.mark.parametrize("bundle", ["com.apple.TVAirPlay", "com.apple.airplayd", OUR_BUNDLE_ID])
def test_paused_from_the_client_that_was_playing_is_a_pause_report(bundle):
    assert is_pause_report(MrNowPlaying(bundle, "Paused"), [MrNowPlaying(bundle, "Playing")])


@pytest.mark.parametrize(
    "signal",
    [
        MrNowPlaying("com.apple.Music", "Paused"),  # another app's own pause
        MrNowPlaying(None, "Paused"),  # unattributed: not evidence
        MrNowPlaying("com.apple.TVAirPlay", None),
        MrNowPlaying("com.apple.TVAirPlay", "Playing"),
        ReceiverState(rate=None, state="paused"),
    ],
)
def test_anything_else_is_not_a_pause_report(signal):
    assert not is_pause_report(signal, [MrNowPlaying("com.apple.TVAirPlay", "Playing")])
