"""Offering the default "Weather alerts" activity once: added on an upgrade or first start when the NWS covers the
home point, never again after (a deleted activity stays deleted).

`SettingsStore.save` stays the only writer. This reads the current settings and version after the request returns
and saves in the same synchronous span, with no await between, so it cannot lose a race with an API save.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace

from director.activities.model import NWS_ALERTS, Activity
from director.nws.fetch import NwsFetch, NwsFetchFailed
from director.rules import slugify
from director.settings import MAX_ACTIVITIES
from director.settings_store import SettingsReadOnly, SettingsStore, StaleVersion

_LOGGER = logging.getLogger(__name__)

ACTIVITY_NAME = "Weather alerts"
COVERED = 200
NOT_COVERED = 404  # the NWS answers a point outside its forecast area with this


def _new_activity(taken: frozenset[str]) -> Activity:
    return Activity(id=slugify(ACTIVITY_NAME, taken, fallback="weather-alerts"), name=ACTIVITY_NAME, enabled=True,
                    entity=NWS_ALERTS, template={"type": "alert"})


async def seed_weather_alerts(store: SettingsStore, fetch: NwsFetch, points_url: str,
                              saved: Callable[[], None]) -> None:
    """Ask the NWS whether it covers the home point and record the answer. Any other failure changes nothing, so
    the next start asks again. `saved` runs after a save, as after an API save."""
    if store.current().weather_alerts_seeded:
        return
    if store.read_only:
        _LOGGER.info("not seeding the Weather alerts activity: the settings file couldn't be loaded, saves are blocked")
        return
    try:
        reply = await fetch(points_url)
    except NwsFetchFailed as exc:
        _LOGGER.warning("could not check NWS coverage, will retry at the next start: %s", exc)
        return
    if reply.status not in (COVERED, NOT_COVERED):
        _LOGGER.warning("could not check NWS coverage (HTTP %s), will retry at the next start", reply.status)
        return
    current, version = store.current(), store.version  # no await from here to the save
    if current.weather_alerts_seeded:
        return
    activities = current.activities
    if reply.status == COVERED and len(activities) >= MAX_ACTIVITIES:
        _LOGGER.warning("not adding the Weather alerts activity: the activities list is full")
    elif reply.status == COVERED:
        # First, because selection shows the first active activity: an appended one would sit behind the others.
        activities = (_new_activity(frozenset(a.id for a in activities)), *activities)
    try:
        store.save(version, replace(current, activities=activities, weather_alerts_seeded=True))
    except (OSError, StaleVersion, SettingsReadOnly) as exc:
        _LOGGER.warning("could not save the Weather alerts seed, will retry at the next start: %s", exc)
        return
    saved()
