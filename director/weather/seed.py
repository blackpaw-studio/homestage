"""Offering the default built-in "Rain" activity once: added on an upgrade or first start, never again after (a
deleted activity stays deleted). Skipped when a rain activity already exists, so a Home Assistant one is left alone.

No network, so it is synchronous: it reads the current settings and version and saves in one span, with no await
between, and `SettingsStore.save` stays the only writer.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace

from director.activities.model import WEATHER_RAIN, Activity
from director.rules import slugify
from director.settings import MAX_ACTIVITIES
from director.settings_store import SettingsReadOnly, SettingsStore, StaleVersion

_LOGGER = logging.getLogger(__name__)

ACTIVITY_NAME = "Rain"


def _new_activity(taken: frozenset[str]) -> Activity:
    return Activity(id=slugify(ACTIVITY_NAME, taken, fallback="rain"), name=ACTIVITY_NAME, enabled=True,
                    entity=WEATHER_RAIN, template={"type": "rain"})


def _inserted(activities: tuple[Activity, ...], rain: Activity) -> tuple[Activity, ...]:
    """First, because selection shows the first active activity, but behind a leading alert."""
    at = 1 if activities and activities[0].template.type == "alert" else 0
    return (*activities[:at], rain, *activities[at:])


def seed_rain(store: SettingsStore, saved: Callable[[], None]) -> None:
    """Record that the Rain activity was offered, adding it when there is no rain activity yet and room for one.
    `saved` runs after a save, as after an API save."""
    if store.current().rain_seeded:
        return
    if store.read_only:
        _LOGGER.info("not seeding the Rain activity: the settings file couldn't be loaded, saves are blocked")
        return
    current, version = store.current(), store.version
    activities = current.activities
    if any(a.template.type == "rain" for a in activities):
        pass  # the person's own rain activity is the one to show
    elif len(activities) >= MAX_ACTIVITIES:
        _LOGGER.warning("not adding the Rain activity: the activities list is full")
    else:
        activities = _inserted(activities, _new_activity(frozenset(a.id for a in activities)))
    try:
        store.save(version, replace(current, activities=activities, rain_seeded=True))
    except (OSError, StaleVersion, SettingsReadOnly) as exc:
        _LOGGER.warning("could not save the Rain seed, will retry at the next start: %s", exc)
        return
    saved()
