"""WMO weather codes, as Open-Meteo reports them, reduced to a word, an icon and what is falling."""

from __future__ import annotations

from typing import NamedTuple

RAIN, SNOW, STORM = "rain", "snow", "storm"
_NIGHT_ICONS = {"sun": "moon"}


class Condition(NamedTuple):
    word: str | None
    icon: str | None  # sun, moon, partly, cloud, fog, rain, storm or snow
    wet: str | None  # RAIN, SNOW, STORM or nothing


_UNKNOWN = Condition(None, None, None)
_TABLE = (
    ((0,), Condition("Clear", "sun", None)),
    ((1,), Condition("Mostly clear", "sun", None)),
    ((2,), Condition("Partly cloudy", "partly", None)),
    ((3,), Condition("Cloudy", "cloud", None)),
    ((45, 48), Condition("Fog", "fog", None)),
    ((51, 53, 55), Condition("Drizzle", "rain", RAIN)),
    ((56, 57), Condition("Freezing drizzle", "rain", RAIN)),
    ((61, 63, 65), Condition("Rain", "rain", RAIN)),
    ((66, 67), Condition("Freezing rain", "rain", RAIN)),
    ((71, 73, 75, 77), Condition("Snow", "snow", SNOW)),
    ((80, 81, 82), Condition("Showers", "rain", RAIN)),
    ((85, 86), Condition("Snow showers", "snow", SNOW)),
    ((95, 96, 99), Condition("Storms", "storm", STORM)),
)
_BY_CODE = {code: condition for codes, condition in _TABLE for code in codes}


def condition(code: int | None, is_day: bool = True) -> Condition:
    """An unknown or missing code has no word and no icon."""
    found = _BY_CODE.get(code, _UNKNOWN)
    return found if is_day else found._replace(icon=_NIGHT_ICONS.get(found.icon, found.icon))
