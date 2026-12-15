"""The scorebug's period label and game clock: ESPN's `shortDetail` and period as a sport would say them.

Both sources carry Team Tracker's attributes: `quarter` is the status period and `clock` the status `shortDetail`
(`5:00 - 2nd`, `Halftime`, `Top 5th`, `End of 3rd`, `Final/OT`), alongside `sport` (Team Tracker) and `league` (both).
Pure functions of an entity, so the template only lays out what comes back:

    basketball / football   Q1–Q4, OT, 2OT …  (men's college basketball: H1, H2)   clock: `5:00`
    hockey                  P1–P3, OT, 2OT …, SO                                    clock: `12:41`
    baseball                ▲5 / ▼5 (top / bottom), MID 5, END 5                    no clock
    any sport               HALF, DELAY; `END Q3` at an intermission                no clock
    anything else           the `quarter` as sent, the clock without its ` - …` tail, never cut mid-word
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from director.ha import EntityData

MAX_CHARS = 8  # what the island has room for in either slot
FINAL, PRE, LIVE = "FINAL", "PRE", "LIVE"
UP, DOWN = "▲", "▼"  # both are in Inter Display; the header draws them at the label's size


@dataclass(frozen=True)
class Rules:
    prefix: str  # `Q1`, `P2`, `H2`; empty for baseball's bare inning
    regulation: int


BASKETBALL, FOOTBALL, HOCKEY, HALVES = Rules("Q", 4), Rules("Q", 4), Rules("P", 3), Rules("H", 2)
BASEBALL = Rules("", 9)
SPORTS = {"basketball": BASKETBALL, "football": FOOTBALL, "hockey": HOCKEY, "baseball": BASEBALL}
LEAGUES = {"nba": BASKETBALL, "wnba": BASKETBALL, "ncaaw": BASKETBALL, "ncaam": HALVES, "nfl": FOOTBALL,
           "ncaaf": FOOTBALL, "nhl": HOCKEY, "mlb": BASEBALL}

_CLOCK = r"\d{1,2}:\d{2}(?:\.\d)?|\d{1,2}\.\d"
_PLAIN_CLOCK = re.compile(rf"^(?:{_CLOCK})$")
_PERIOD_WORD = r"(?: Half| Qtr| Quarter| Period)?"  # ESPN's college `2nd Half`
_LIVE_DETAIL = re.compile(rf"^(?P<clock>{_CLOCK}) - (?P<period>\S+){_PERIOD_WORD}$")
_END_OF = re.compile(rf"^End of (?P<period>\S+){_PERIOD_WORD}$", re.I)
_INNING = re.compile(r"^(?P<half>Top|Bot|Bottom|Mid|Middle|End) (?P<n>\d{1,2})(?:st|nd|rd|th)$", re.I)
_ORDINAL = re.compile(r"^(?P<n>\d{1,2})(?:st|nd|rd|th)$", re.I)
_OVERTIME = re.compile(r"^(?P<k>\d?)OT$", re.I)
_SHOOTOUT = re.compile(r"^(?:SO|Shootout)$", re.I)
_HALFTIME = re.compile(r"^Half(?:time)?$", re.I)
_DELAY = re.compile(r"delay|suspend", re.I)
_TIMEZONE = re.compile(r" [A-Z]{2,4}$")
_HALF_ARROWS = {"top": UP, "bot": DOWN, "bottom": DOWN}


def _text(raw: object) -> str:
    return str(raw).strip() if isinstance(raw, (str, int, float)) and not isinstance(raw, bool) else ""


def _fit(text: str, limit: int = MAX_CHARS) -> str:
    """The leading whole words of `text` that fit `limit` characters: a token is kept or dropped, never halved."""
    out = ""
    for word in text.split():
        candidate = f"{out} {word}".strip()
        if len(candidate) > limit:
            break
        out = candidate
    return out


def _rules(attrs: Mapping[str, Any]) -> Rules | None:
    league, sport = _text(attrs.get("league")).lower(), _text(attrs.get("sport")).lower()
    return LEAGUES.get(league) or SPORTS.get(sport)


def _overtime(k: int) -> str:
    return "OT" if k == 1 else f"{k}OT"


def _period(rules: Rules, token: str) -> str | None:
    """`2nd` → `Q2`; `OT` / `2OT` as they are; the first period past regulation is overtime."""
    if _SHOOTOUT.match(token):
        return "SO" if rules is HOCKEY else None
    if (ot := _OVERTIME.match(token)) is not None:
        return _overtime(int(ot["k"] or 1))
    if (n := _ORDINAL.match(token)) is None:
        return None
    number = int(n["n"])
    return f"{rules.prefix}{number}" if number <= rules.regulation else _overtime(number - rules.regulation)


def _from_quarter(rules: Rules, quarter: object) -> str | None:
    text = _text(quarter)
    return _period(rules, f"{text}th") if text.isdigit() else None


def _baseball(detail: str) -> tuple[str, str] | None:
    found = _INNING.match(detail)
    if found is None:
        return None
    half, inning = found["half"].lower(), int(found["n"])
    if half in _HALF_ARROWS:
        return f"{_HALF_ARROWS[half]}{inning}", ""
    return f"{'MID' if half == 'middle' else half.upper()} {inning}", ""


def _clocked(rules: Rules, detail: str, quarter: object) -> tuple[str, str] | None:
    """`5:00 - 2nd`, a bare `5:00` (the period then from `quarter`), `End of 2nd`, a shootout."""
    if (live := _LIVE_DETAIL.match(detail)) is not None:
        label = _period(rules, live["period"]) or _from_quarter(rules, quarter)
        return None if label is None else (label, live["clock"])
    if _PLAIN_CLOCK.match(detail):
        label = _from_quarter(rules, quarter)
        return None if label is None else (label, detail)
    if (end := _END_OF.match(detail)) is not None:
        label = _period(rules, end["period"])
        return None if label is None else (f"END {label}", "")
    label = _period(rules, detail) if _SHOOTOUT.match(detail) else None
    return None if label is None else (label, "")


def _known(rules: Rules, detail: str, quarter: object) -> tuple[str, str] | None:
    return _baseball(detail) if rules is BASEBALL else _clocked(rules, detail, quarter)


def _scheduled(detail: str) -> str:
    """`2/19 - 1:05 PM EST` → `1:05 PM`: the date and zone are not what a glance wants."""
    return _fit(_TIMEZONE.sub("", detail.rsplit(" - ", 1)[-1]))


def period_clock(entity: EntityData) -> tuple[str, str]:
    """`(label, clock)` for the status block; the clock is empty when there is nothing under the label."""
    attrs, detail = entity.attributes, _text(entity.attributes.get("clock"))
    if entity.state == "POST":
        return FINAL, ""
    if entity.state == PRE:
        return PRE, _scheduled(detail)
    if _HALFTIME.match(detail):
        return "HALF", ""
    if _DELAY.search(detail):
        return "DELAY", ""
    rules = _rules(attrs)
    known = None if rules is None else _known(rules, detail, attrs.get("quarter"))
    if known is not None:
        return known
    default = LIVE if entity.state == "IN" else entity.state
    return _fit(_text(attrs.get("quarter"))) or default, _fit(detail.split(" - ")[0])
