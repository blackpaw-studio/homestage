"""Which song an event card shows, from what its player reports. Pure: the time is passed in.

A pause keeps the song for a minute, and a player that stops or goes away keeps it for a few seconds, so neither the
gap between two tracks nor a network blip flashes the song area. Only a song that has played is ever shown.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from PIL import Image

from director.card.event.model import Song
from director.now_playing_state import NpState

PAUSE_HOLD_S = 60.0
QUIET_HOLD_S = 5.0  # idle, stopped, disconnected, or playing something without a title
ART_WAIT_S = 2.0  # how long a new song waits for its artwork before it shows without
_ACTIVE = frozenset({"playing", "loading", "seeking"})


@dataclass(frozen=True)
class SongGate:
    shown: Song | None = None
    quiet_since: float | None = None  # when the player last went quiet; None while it plays
    quiet_for: float = 0.0  # how long the song outlives that
    waiting: Song | None = None  # the song now playing, held back for its artwork
    waiting_since: float = 0.0


def _title(state: NpState) -> str:
    return " ".join((state.title or "").split())


def playing_song(state: NpState | None, art: Image.Image | None) -> Song | None:
    """The song `state` is playing now, if it is playing one."""
    if state is None or state.status != "connected" or state.play_state not in _ACTIVE or not _title(state):
        return None
    return _named(state, art)


def _named(state: NpState, art: Image.Image | None) -> Song:
    return Song(_title(state), " ".join((state.artist or "").split()) or None, art,
                None if art is None else state.artwork_hash)


def advance(gate: SongGate, state: NpState | None, art: Image.Image | None, mono: float) -> SongGate:
    """The gate at `mono`, when the player reports `state` and its artwork is `art` (None: not here yet)."""
    song = playing_song(state, art)
    if song is not None:
        return _playing(gate, song, mono)
    connected = state is not None and state.status == "connected"
    if connected and state.play_state == "loading":  # the next track, before it has a name
        return SongGate(gate.shown)
    if gate.waiting is not None:  # it was playing when the player went quiet, so it is the one to keep
        gate = SongGate(gate.waiting)
    if gate.shown is None:
        return SongGate()
    if not connected or state.play_state != "paused":
        return _quiet(gate, QUIET_HOLD_S, mono)
    paused = _named(state, art)
    if gate.shown.art is None and art is not None and _same(gate.shown, paused):
        gate = replace(gate, shown=paused)
    return _quiet(gate, PAUSE_HOLD_S, mono)


def _same(a: Song, b: Song) -> bool:
    """Whether they are one song, whatever artwork each has."""
    return (a.title, a.artist) == (b.title, b.artist)


def _playing(gate: SongGate, song: Song, mono: float) -> SongGate:
    if song.art is not None:
        return SongGate(song)
    held = gate.shown
    if held is not None and _same(held, song):
        return SongGate(held)  # the same song: its artwork, if it had one, still belongs to it
    if gate.waiting is None or gate.waiting.title != song.title:
        return SongGate(held, waiting=song, waiting_since=mono)
    if mono - gate.waiting_since < ART_WAIT_S:
        return SongGate(held, waiting=song, waiting_since=gate.waiting_since)
    return SongGate(song)


def _quiet(gate: SongGate, hold: float, mono: float) -> SongGate:
    if gate.quiet_since is None or gate.quiet_for != hold:
        return SongGate(gate.shown, mono, hold)
    return gate if mono - gate.quiet_since < hold else SongGate()
