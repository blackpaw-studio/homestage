"""What `briefing.day` carries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from director.agenda.events import Event


@dataclass(frozen=True)
class Game:
    title: str
    start: datetime


@dataclass(frozen=True)
class DayBriefing:
    today: tuple[Event, ...] | None  # the whole day's, ended ones too; None: no calendar has current data
    all_loaded: bool
    tomorrow: Event | None
    games: tuple[Game, ...]
