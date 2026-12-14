"""Weather rules: a rule's `weather` trigger matched against the built-in sources (NWS alerts, the rain nowcast).

Pure: it reads the two sources through injected readers and asks the same helpers the activities use
(`has_qualifying`, `wet_flags`), so a rule and the header never disagree about what an alert or a wet minute is.
Unavailable data (no snapshot, stale or malformed data, an NWS miss) never matches. Home Assistant is not involved.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from director.activities.alerts import alert_list, has_qualifying
from director.activities.model import NWS_ALERTS, SEVERITY_ORDER, WEATHER_RAIN
from director.activities.probe import wet_flags
from director.ha import EntityData
from director.rules import DEFAULT_WEATHER_SEVERITY, DEFAULT_WITHIN_MIN, WeatherTrigger
from director.settings import EffectiveSettings

Reader = Callable[[], EntityData | None]


@dataclass(frozen=True)
class WeatherReaders:
    """The built-in sources as the runner sees them: their current entities, and whether the NWS covers the home
    point (None until known)."""

    alerts: Reader
    rain: Reader
    nws_covered: Callable[[], bool | None]


NO_WEATHER = WeatherReaders(lambda: None, lambda: None, lambda: None)


def _floor(trigger: WeatherTrigger) -> str:
    return next(s for s in SEVERITY_ORDER if s.lower() == (trigger.min_severity or DEFAULT_WEATHER_SEVERITY))


def weather_matches(trigger: WeatherTrigger, readers: WeatherReaders, now: datetime) -> bool:
    if trigger.condition == "alert":
        data = readers.alerts()
        return data is not None and has_qualifying(data.attributes, _floor(trigger), now) is True
    data = readers.rain()
    flags = None if data is None else wet_flags(data.attributes, now)
    if not flags:
        return False
    if trigger.condition == "raining":
        return flags[0]
    return any(flags[:trigger.within_min or DEFAULT_WITHIN_MIN])


def weather_status(readers: WeatherReaders, now: datetime) -> dict[str, str]:
    """Whether each built-in source can answer a rule right now, for the editor's status line: `ok`, `waiting`
    (no usable data yet), or for alerts `not_covered` (the NWS doesn't cover the location)."""
    alerts = readers.alerts()
    rain = readers.rain()
    if readers.nws_covered() is False:
        alert_status = "not_covered"
    else:
        alert_status = "ok" if alerts is not None and alert_list(alerts.attributes) is not None else "waiting"
    rain_status = "ok" if rain is not None and wet_flags(rain.attributes, now) is not None else "waiting"
    return {"alerts": alert_status, "rain": rain_status}


_SOURCE_OF = {"alert": NWS_ALERTS, "raining": WEATHER_RAIN, "rain_within": WEATHER_RAIN}


def wants(settings: EffectiveSettings, entity_id: str) -> bool:
    """Whether anything reads the built-in source `entity_id`: an enabled activity on it, or an enabled weather rule
    whose condition reads it. A source nothing wants is not polled."""
    activities = any(a.enabled and entity_id in a.entities for a in settings.activities)
    rules = any(r.enabled and isinstance(r.trigger, WeatherTrigger) and _SOURCE_OF[r.trigger.condition] == entity_id
                for r in settings.rules)
    return activities or rules
