"""What an event card shows, and what its feed needs from the director."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timezone, tzinfo
from typing import Any, Literal

from PIL import Image

from director.card.header.renderer import InnerRenderer
from director.card.np_feed import NowPlayingLive
from director.card.render_pool import RenderPool
from director.rules import DEFAULT_PLAYBACK_DELAY_S

RESUME_S = 120.0  # a card back on screen this soon carries on instead of replaying its entrance


@dataclass(frozen=True)
class EventSpec:
    name: str  # empty for New Year
    age: int | None = None  # 1-120
    player: str | None = None  # the player's key: an Apple TV slug or a Home Assistant entity
    kind: Literal["birthday", "new_year"] = "birthday"
    messages: tuple[str, ...] = ()  # the fine print, in the order it is shown
    entity: str | None = None  # New Year: on says celebrate
    playback_delay_s: float = DEFAULT_PLAYBACK_DELAY_S  # New Year: how long a frame takes to be seen


@dataclass(frozen=True)
class Song:
    title: str
    artist: str | None = None
    art: Image.Image | None = field(default=None, compare=False)
    art_key: str | None = None  # the artwork's hash, set only once `art` is here


class EventSessions:
    """When each event source began, so a retry or a short pop-up resumes mid-show. Loop-only."""

    def __init__(self) -> None:
        self._epochs: dict[str, tuple[float, float]] = {}  # source id -> (began, last touched)

    def begin(self, source_id: str, mono: float) -> float:
        """The time this source's show began: the earlier one if it was on screen recently."""
        known = self._epochs.get(source_id)
        epoch = known[0] if known is not None and mono - known[1] <= RESUME_S else mono
        self._epochs[source_id] = (epoch, mono)
        return epoch

    def touch(self, source_id: str, mono: float) -> None:
        """The source is on screen at `mono`."""
        known = self._epochs.get(source_id)
        if known is not None:
            self._epochs[source_id] = (known[0], mono)


@dataclass(frozen=True)
class EventKit:
    live: NowPlayingLive | None
    headed: Callable[[InnerRenderer], Any]  # adds the header: weather alerts only, no clock
    sessions: EventSessions
    frame_pool: Callable[[], RenderPool]  # a new one-thread pool per feed; the feed shuts it down
    size: int
    # New Year: an entity's state as it is now (None: not known), and the home's time zone.
    state: Callable[[str], str | None] = lambda entity_id: None
    zone: Callable[[], tzinfo] = lambda: timezone.utc
