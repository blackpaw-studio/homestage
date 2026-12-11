"""What each template needs from its entity, and when it is active unless `active_when` says otherwise.

A probe never draws: it reads the entity and answers "is this data usable" and "is the default condition met". It
runs for every enabled activity on every selection, so it stays cheap and pure.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from director.activities.model import Activity, RainTemplate, ScoreTemplate, TextTemplate
from director.ha import EntityData

RAIN_THRESHOLD_MM = 0.1  # a minute above this counts as rain
RAIN_WINDOW = timedelta(minutes=60)
RAIN_MAX_AGE = timedelta(minutes=15)  # the first forecast minute may be this far behind now
MINUTE = timedelta(minutes=1)
SCORE_REQUIRED = ("team_abbr", "opponent_abbr", "team_score", "opponent_score")
SCORE_LIVE_STATE = "IN"


@dataclass(frozen=True)
class Valid:
    """The data is usable; `active` is the template's default condition."""

    active: bool


@dataclass(frozen=True)
class Invalid:
    reason: str


Verdict = Valid | Invalid


def _instant(raw: object) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def _number(raw: object) -> float | None:
    return float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else None


def rain_series(attributes: Mapping[str, Any], attribute: str) -> tuple[tuple[datetime, float], ...] | None:
    """The per-minute `(time, mm/h)` list in `attribute`, in time order; None when it is missing or malformed."""
    raw = attributes.get(attribute)
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)) or not raw:
        return None
    points = []
    for item in raw:
        at = _instant(item.get("datetime")) if isinstance(item, Mapping) else None
        mm = _number(item.get("precipitation")) if isinstance(item, Mapping) else None
        if at is None or mm is None:
            return None
        points.append((at, mm))
    return tuple(sorted(points))


def _rain(template: RainTemplate, entity: EntityData, now: datetime) -> Verdict:
    series = rain_series(entity.attributes, template.attribute)
    if series is None:
        return Invalid(f"rain data missing: no usable {template.attribute!r} attribute")
    age = now - series[0][0]
    if age > RAIN_MAX_AGE:
        # No age in the text: it would change every minute and the reason log would repeat it each time.
        return Invalid(f"rain data stale (more than {int(RAIN_MAX_AGE.total_seconds() // 60)} min old)")
    coming = (mm for at, mm in series if now - MINUTE < at <= now + RAIN_WINDOW)
    return Valid(any(mm > RAIN_THRESHOLD_MM for mm in coming))


def _score(_: ScoreTemplate, entity: EntityData, now: datetime) -> Verdict:
    missing = [name for name in SCORE_REQUIRED if entity.attributes.get(name) is None]
    if missing:
        return Invalid(f"score data missing: no {missing[0]!r} attribute")
    return Valid(entity.state == SCORE_LIVE_STATE)


def _text(template: TextTemplate, entity: EntityData, now: datetime) -> Verdict:
    return Valid(True)


_PROBES: dict[str, Callable[[Any, EntityData, datetime], Verdict]] = {
    "rain": _rain, "score": _score, "text": _text,
}


def probe(activity: Activity, entity: EntityData, now: datetime) -> Verdict:
    return _PROBES[activity.template.type](activity.template, entity, now)
