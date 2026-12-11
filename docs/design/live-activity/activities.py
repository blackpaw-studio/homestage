"""Live-activity models and fixture data for the mockups. Nothing here calls HA."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

import prims  # noqa: F401  (puts the repo on sys.path)
from director.card.format import wall_clock
from director.card.layout import GOLD

LIGHT_MM, HEAVY_MM, CHART_MAX_MM = 1.0, 4.0, 8.0  # mm/h: the intensity bands and the chart's full height


@dataclass(frozen=True)
class RainNextHour:
    mm: tuple[float, ...]  # mm/h for each of the next 60 minutes


@dataclass(frozen=True)
class Scoreboard:
    teams: tuple[tuple[str, str, str, int], ...]  # (abbr, monogram, colour, score) × 2, away first
    period: str
    clock: str
    live: bool = True
    note: str = ""  # a short status ("Power play"), shown only where it fits


@dataclass(frozen=True)
class Note:
    title: str
    detail: str
    accent: str


Activity = RainNextHour | Scoreboard | Note


def rain_fixture() -> RainNextHour:
    """Dry for 12 minutes, then a band that builds to heavy around +30 and tails off by +56."""
    def mm(m: int) -> float:
        if m < 12 or m > 56:
            return 0.0
        return max(0.15, 6.8 * math.exp(-((m - 31) / 9.0) ** 2) + 0.35 + 0.25 * math.sin(m * 1.7))
    return RainNextHour(tuple(mm(m) for m in range(60)))


RAIN_FIX = rain_fixture()
SCORE_FIX = Scoreboard((("HAR", "H", "#1f8a8a", 3), ("SUM", "S", "#c8293c", 2)), "P2", "12:41",
                       note="Power play")
NOTE_FIX = Note("Garage door open", "Open for 14 min", GOLD)


def level(mm: float) -> str:
    return "Heavy" if mm >= HEAVY_MM else "Moderate" if mm >= LIGHT_MM else "Light"


@dataclass(frozen=True)
class RainFacts:
    start: int | None  # minutes until it starts (0: raining now); None: dry all hour
    level: str  # the peak's intensity band
    peak_at: str  # the peak's wall-clock time


def rain_facts(a: RainNextHour, now: datetime) -> RainFacts:
    start = next((i for i, v in enumerate(a.mm) if v > 0), None)
    peak = max(range(len(a.mm)), key=lambda i: a.mm[i])
    at = wall_clock(now + timedelta(minutes=peak), now.tzinfo)  # type: ignore[arg-type]
    return RainFacts(start, level(a.mm[peak]), at)


def rain_headline(a: RainNextHour, now: datetime) -> tuple[str, str]:
    f = rain_facts(a, now)
    if f.start is None:
        return "No rain for the next hour", ""
    head = "Rain now" if f.start == 0 else f"Rain starting in {f.start} min"
    return head, f" · {f.level} by {f.peak_at}"
