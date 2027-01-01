"""Playing behind an old pause: what pyatv reads as paused although the app has since moved on.

Some apps update their now-playing info (a rate above zero, a new elapsed time) and leave the
explicit playback state at an earlier pause. pyatv trusts the state and drops its timestamp, so
importing this module wraps `PlayerState.handle_set_state` to keep it. The wrap is on the class,
so it also covers messages heard while connecting, and it runs before pyatv tells any listener.
Whatever pyatv no longer offers reads as "nothing to override"; nothing here raises or logs.
"""

from __future__ import annotations

import contextlib
import math
from typing import Any

COCOA_EPOCH_S = 978_307_200.0  # 2001-01-01 in Unix seconds
_STATE_AT = "_homestage_state_at"  # the Cocoa time of a player's last playback state
_WRAPPED = "_homestage_keeps_state_at"


def stale_pause_position(*, paused: bool, rate: float | None, elapsed: float | None, elapsed_at: float | None,
                         state_at: float | None, duration: float | None, now: float) -> float | None:
    """The position if a "paused" player is really playing, else None.

    `elapsed_at` and `state_at` are Cocoa times, `now` is Unix time. Past the duration it is
    None too: an item that ended without a state update must not play forever.
    """
    if not paused or rate is None or elapsed_at is None or state_at is None:
        return None
    if not (rate > 0 and elapsed_at > state_at):
        return None
    position = (elapsed or 0.0) + (now - COCOA_EPOCH_S - elapsed_at) * rate
    if not math.isfinite(position) or (duration is not None and position > duration):
        return None
    return max(position, 0.0)


def keep_state_timestamps() -> None:
    """Have pyatv's player states remember when their playback state was set. Safe to repeat."""
    try:
        from pyatv.protocols.mrp.player_state import PlayerState

        original = PlayerState.handle_set_state
    except (ImportError, AttributeError):
        return
    if getattr(original, _WRAPPED, False):
        return

    def handle_set_state(player: Any, setstate: Any) -> Any:
        result = original(player, setstate)
        with contextlib.suppress(Exception):  # never disturb pyatv's own handling
            if setstate.HasField("playbackState"):
                stamped = setstate.HasField("playbackStateTimestamp")
                setattr(player, _STATE_AT, setstate.playbackStateTimestamp if stamped else None)
        return result

    setattr(handle_set_state, _WRAPPED, True)
    PlayerState.handle_set_state = handle_set_state


def read_stale_pause(metadata: Any, now: float) -> float | None:
    """`stale_pause_position` for the active MRP player behind pyatv's metadata facade."""
    try:
        from pyatv.const import Protocol
        from pyatv.protocols.mrp import protobuf as pb

        player = metadata.get(Protocol.MRP).psm.playing
        duration = player.metadata_field("duration")
        return stale_pause_position(
            paused=player._playback_state == pb.PlaybackState.Paused,
            rate=player.metadata_field("playbackRate"),
            elapsed=player.metadata_field("elapsedTime"),
            elapsed_at=player.metadata_field("elapsedTimeTimestamp"),
            state_at=getattr(player, _STATE_AT, None),
            duration=duration if duration is not None and duration > 0 else None,
            now=now)
    except Exception:  # noqa: BLE001 - pyatv internals moved or the link closed: trust pyatv's state
        return None


keep_state_timestamps()
