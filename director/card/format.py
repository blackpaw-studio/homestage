"""Card field values as the HomeView shows them.

A value is the entity's state, or the named attribute. Hidden values (unknown,
unavailable, empty, missing, non-scalar) give None. Timestamps (a state with
`device_class: timestamp`, or any ISO-8601 string carrying an offset) render as local
time plus a relative time: "7:42 PM · in 12 min". Other states carry their unit;
attribute values render raw.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, tzinfo

from director.ha import EntityData

HIDDEN = frozenset({"unknown", "unavailable"})
NOW_WINDOW_S = 60
NO_SPACE_UNITS = ("%", "°")  # "45%", but "21.5 °C" and "1.6 km"
SEP = " · "
# A full date-time with an explicit offset: what HA and most integrations emit for instants.
_ISO_WITH_OFFSET = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})$")


_CODE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")


def humanize_code(text: str) -> str:
    """A snake_case code reads as text: "in_the_works" -> "In the works". Anything else is unchanged."""
    return text.replace("_", " ").capitalize() if _CODE.match(text) else text


def field_value(entity: EntityData | None, attribute: str | None, now: datetime, tz: tzinfo) -> str | None:
    """The formatted value, or None when the field is hidden."""
    text = _raw_text(entity, attribute)
    if entity is None or text is None:
        return None
    if _instant_like(entity, attribute, text):
        moment = _parse_instant(text)
        return format_instant(moment, now, tz) if moment is not None else text
    text = humanize_code(text)
    unit = entity.attributes.get("unit_of_measurement") if attribute is None else None
    return _with_unit(text, unit) if isinstance(unit, str) and unit.strip() else text


def is_instant(entity: EntityData | None, attribute: str | None) -> bool:
    """Whether the field shows a moment ("7:42 PM · in 12 min"): the card's lead line candidate."""
    text = _raw_text(entity, attribute)
    return (entity is not None and text is not None and _instant_like(entity, attribute, text)
            and _parse_instant(text) is not None)


def raw_text(entity: EntityData | None, attribute: str | None) -> str | None:
    """The state or attribute as one line of text, unformatted (a status code stays a code)."""
    return _raw_text(entity, attribute)


def instant(entity: EntityData | None, attribute: str | None) -> datetime | None:
    """The moment a timestamp field holds, or None when it holds no moment."""
    text = _raw_text(entity, attribute)
    if entity is None or text is None or not _instant_like(entity, attribute, text):
        return None
    return _parse_instant(text)


def _raw_text(entity: EntityData | None, attribute: str | None) -> str | None:
    """The state or attribute as one line of text, or None when it is hidden."""
    if entity is None:
        return None
    raw = entity.state if attribute is None else entity.attributes.get(attribute)
    if raw is None or isinstance(raw, (dict, list, tuple, set)):
        return None
    text = " ".join(str(raw).split())
    return None if not text or text in HIDDEN else text


def _instant_like(entity: EntityData, attribute: str | None, text: str) -> bool:
    is_timestamp = attribute is None and entity.attributes.get("device_class") == "timestamp"
    return is_timestamp or _ISO_WITH_OFFSET.match(text) is not None


def _parse_instant(text: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _with_unit(text: str, unit: str) -> str:
    unit = unit.strip()
    return f"{text}{unit}" if unit in NO_SPACE_UNITS else f"{text} {unit}"


def format_instant(moment: datetime, now: datetime, tz: tzinfo) -> str:
    """"7:42 PM · in 12 min", "7:27 PM · 3 min ago", "7:30 PM · now"."""
    return f"{clock_time(moment, tz)}{SEP}{relative(moment, now)}"


def clock_time(moment: datetime, tz: tzinfo) -> str:
    local = moment.astimezone(tz)
    hour = local.hour % 12 or 12
    return f"{hour}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}"


def short_time(moment: datetime, tz: tzinfo) -> str:
    """"6 PM", or "6:30 PM" when the minutes aren't zero."""
    local = moment.astimezone(tz)
    hour = local.hour % 12 or 12
    suffix = "AM" if local.hour < 12 else "PM"
    return f"{hour} {suffix}" if local.minute == 0 else f"{hour}:{local.minute:02d} {suffix}"


def wall_clock(moment: datetime, tz: tzinfo) -> str:
    """The card's clock: "7:46", h:mm on a 12-hour dial, no AM/PM."""
    local = moment.astimezone(tz)
    return f"{local.hour % 12 or 12}:{local.minute:02d}"


def relative(moment: datetime, now: datetime) -> str:
    seconds = (moment - now).total_seconds()
    if abs(seconds) < NOW_WINDOW_S:
        return "now"
    return f"in {span(seconds)}" if seconds > 0 else f"{span(seconds)} ago"


def span(seconds: float) -> str:
    """A length of time to the nearest minute: "18 min", "1 h", "1 h 5 min"."""
    hours, mins = divmod(int(abs(seconds) / 60 + 0.5), 60)
    return " ".join(part for part in (f"{hours} h" if hours else "", f"{mins} min" if mins or not hours else "") if part)


MINUTE_UNIT = "min"
MAX_MINUTES_LEFT = 7 * 24 * 60  # a week: more is a sentinel (4294967295 for "none"), and would overflow the date


def minutes_left(entity: EntityData | None, attribute: str | None) -> float | None:
    """A finite number of minutes from 0 to a week: a numeric state with no unit or `min`, or an attribute.
    Any other unit (seconds, hours) is not guessed at: None."""
    value = _number(entity, attribute)
    if entity is None or value is None or not 0 <= value <= MAX_MINUTES_LEFT:
        return None
    unit = entity.attributes.get("unit_of_measurement") if attribute is None else None
    return value if unit is None or (isinstance(unit, str) and unit.strip() in ("", MINUTE_UNIT)) else None


def percent_value(entity: EntityData | None, attribute: str | None) -> float | None:
    """A finite number from 0 to 100, else None."""
    value = _number(entity, attribute)
    return value if value is not None and 0 <= value <= 100 else None


def _number(entity: EntityData | None, attribute: str | None) -> float | None:
    """The field as a finite float: HA states are untrusted text, and float() accepts "nan" and "inf"."""
    text = _raw_text(entity, attribute)
    try:
        value = float(text) if text is not None else None
    except ValueError:
        return None
    return value if value is not None and math.isfinite(value) else None
