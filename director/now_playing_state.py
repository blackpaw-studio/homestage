"""What one Apple TV is playing, as the Now Playing service sees it. Pure and frozen.

`status` is the link: connecting (also while it retries), connected, or needs_repair (the
credentials were rejected). While the link is down the play state is `unknown`. `position`
was sampled at `updated_at`; while playing, the card advances it on the clock between polls.

`reduce(state, event, app_names)` folds one event (a push update, a poll, the link going up
or down, rejected credentials, artwork arriving) into the next state, and says whether that
wakes the runner (play state, app or status changed) or only redraws the card (any change
the card shows). Needs re-pair is sticky until `Reset` (a re-pair or a library change).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Union

from director.np_metadata import normalise

Status = Literal["connecting", "connected", "needs_repair"]
PLAY_STATES = frozenset({"playing", "paused", "idle", "stopped", "loading", "seeking", "unknown"})


@dataclass(frozen=True)
class Sample:
    """One reading of what's playing, from a push update or a poll."""

    play_state: str
    app_id: str | None
    app_name: str | None
    title: str | None
    artist: str | None
    album: str | None
    series: str | None
    season: int | None
    episode: int | None
    position: float | None
    duration: float | None
    artwork_id: str | None
    media_type: str | None = None  # "music", "video", "tv"; None when MRP doesn't say


@dataclass(frozen=True)
class NpState:
    status: Status = "connecting"
    play_state: str = "unknown"
    app_id: str | None = None
    app_name: str | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    series: str | None = None
    season: int | None = None
    episode: int | None = None
    position: float | None = None  # seconds
    duration: float | None = None  # seconds; None for live streams
    artwork_hash: str | None = None
    updated_at: datetime | None = None
    media_type: str | None = None

    @property
    def playing(self) -> bool:
        return self.status == "connected" and self.play_state == "playing"


# ---- events -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Connecting:
    pass


@dataclass(frozen=True)
class Connected:
    pass


@dataclass(frozen=True)
class Lost:
    pass


@dataclass(frozen=True)
class AuthFailed:
    pass


@dataclass(frozen=True)
class Reset:
    """A re-pair or a library change: start over from connecting."""


@dataclass(frozen=True)
class Push:
    sample: Sample
    at: datetime


@dataclass(frozen=True)
class Poll:
    sample: Sample
    at: datetime


@dataclass(frozen=True)
class ArtworkLoaded:
    artwork_hash: str


Event = Union[Connecting, Connected, Lost, AuthFailed, Reset, Push, Poll, ArtworkLoaded]


@dataclass(frozen=True)
class Changed:
    wake: bool = False  # the runner re-evaluates (play state, app or status)
    render: bool = False  # the card redraws


NOTHING = Changed()
_WAKE_FIELDS = ("status", "play_state", "app_id")


def reduce(state: NpState, event: Event, app_names: Mapping[str, str]) -> tuple[NpState, Changed]:
    if isinstance(event, Reset):
        return _diff(state, NpState())
    if state.status == "needs_repair":
        return state, NOTHING
    if isinstance(event, AuthFailed):
        return _diff(state, NpState(status="needs_repair"))
    if isinstance(event, (Connecting, Lost)):
        return _diff(state, NpState(status="connecting"))
    if isinstance(event, Connected):
        return _diff(state, replace(state, status="connected"))
    if isinstance(event, ArtworkLoaded):
        return state, Changed(render=event.artwork_hash == state.artwork_hash)
    return _diff(state, _sampled(event.sample, event.at, app_names))


def _sampled(sample: Sample, at: datetime, app_names: Mapping[str, str]) -> NpState:
    s = normalise(sample)
    name = app_names.get(s.app_id) if s.app_id is not None else None
    return NpState(status="connected", play_state=s.play_state if s.play_state in PLAY_STATES else "unknown",
                   app_id=s.app_id, app_name=name or s.app_name, title=s.title, artist=s.artist, album=s.album,
                   series=s.series, season=s.season, episode=s.episode, position=s.position, duration=s.duration,
                   artwork_hash=s.artwork_id, updated_at=at, media_type=s.media_type)


def _diff(old: NpState, new: NpState) -> tuple[NpState, Changed]:
    """`new`, unless it differs from `old` only in when it was sampled (then `old`, unchanged)."""
    if replace(new, updated_at=old.updated_at) == old:
        return old, NOTHING
    wake = any(getattr(old, f) != getattr(new, f) for f in _WAKE_FIELDS)
    return new, Changed(wake=wake, render=True)
