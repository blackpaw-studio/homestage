"""NWS alerts as the alert template sees them: parsing the entity's `alerts` attribute, the severity floor, and
the order they are shown in. Pure; the probe and the renderer share it so they never disagree about what qualifies."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from director.activities.model import SEVERITY_ORDER

_UNKNOWN = "Unknown"
_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


def instant(raw: object) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class Alert:
    id: str | None
    event: str
    severity: str  # one of SEVERITY_ORDER
    headline: str | None
    onset: datetime | None
    ends: datetime | None
    sent: datetime | None


def _optional_time(raw: object) -> tuple[bool, datetime | None]:
    """(ok, time): None is fine (no such time); a value that isn't a parseable time is not."""
    if raw is None:
        return True, None
    moment = instant(raw)
    return moment is not None, moment


def _alert(item: object) -> Alert | None:
    if not isinstance(item, Mapping):
        return None
    event, severity = item.get("event"), item.get("severity")
    if not isinstance(event, str) or not isinstance(severity, str):
        return None
    times = [_optional_time(item.get(k)) for k in ("onset", "ends", "sent")]
    if not all(ok for ok, _ in times):
        return None
    text = lambda key: item.get(key) if isinstance(item.get(key), str) else None
    onset, ends, sent = (moment for _, moment in times)
    return Alert(text("id"), event, severity if severity in SEVERITY_ORDER else _UNKNOWN,
                 text("headline"), onset, ends, sent)


def alert_list(attributes: Mapping[str, Any]) -> tuple[Alert, ...] | None:
    """The alerts in the entity's `alerts` attribute; None when it is missing or any item is malformed."""
    raw = attributes.get("alerts")
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return None
    alerts = tuple(_alert(item) for item in raw)
    return None if any(a is None for a in alerts) else alerts  # type: ignore[return-value]


def qualifying(alerts: Sequence[Alert], floor: str, now: datetime) -> tuple[Alert, ...]:
    """Alerts at or above `floor` that haven't ended (an alert with no end stays)."""
    cutoff = SEVERITY_ORDER.index(floor)
    return tuple(a for a in alerts
                 if SEVERITY_ORDER.index(a.severity) <= cutoff and (a.ends is None or a.ends > now))


def has_qualifying(attributes: Mapping[str, Any], floor: str, now: datetime) -> bool | None:
    """Whether the entity holds a current alert at or above `floor`; None when its `alerts` is missing or malformed.
    The alert activity and a weather rule both ask this, so they never disagree."""
    alerts = alert_list(attributes)
    return None if alerts is None else bool(qualifying(alerts, floor, now))


def identity(alert: Alert) -> str:
    """What makes two alerts the same one: event, severity, onset and end. Not the id, which NWS changes each time
    it reissues an alert."""
    times = (None if t is None else t.timestamp() for t in (alert.onset, alert.ends))
    return repr((alert.event, alert.severity, *times))


def _rank(alert: Alert) -> tuple[int, float, str]:
    return SEVERITY_ORDER.index(alert.severity), -(alert.onset or _EPOCH).timestamp(), alert.id or ""


def ordered(alerts: Sequence[Alert]) -> tuple[Alert, ...]:
    """The alerts as they take turns: most severe first, then latest onset (none loses), then id; one of each
    identity."""
    firsts: dict[str, Alert] = {}
    for alert in sorted(alerts, key=_rank):
        firsts.setdefault(identity(alert), alert)
    return tuple(firsts.values())


def top(alerts: Sequence[Alert]) -> Alert | None:
    """The first of `ordered`."""
    return next(iter(ordered(alerts)), None)
