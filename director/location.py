"""The home location (lat, lon, timezone): the YAML default, overridable from the web settings."""

from __future__ import annotations

import logging
from collections.abc import Callable

from director.config import Config, LocationConfig
from director.settings import EffectiveSettings

_LOGGER = logging.getLogger(__name__)

LocationSource = Callable[[], LocationConfig]


def effective_location(cfg: Config, settings: EffectiveSettings) -> LocationConfig:
    """The settings override when one is set, otherwise the YAML location."""
    return settings.location if settings.location is not None else cfg.location


class LiveLocation:
    """The location right now: recomputed from the settings on every call, so a save applies at once.

    `refresh()` (called after a save) tells listeners when it actually moved.
    """

    def __init__(self, default: LocationConfig, settings: Callable[[], EffectiveSettings]) -> None:
        self._default = default
        self._settings = settings
        self._announced = self()
        self._listeners: list[Callable[[], None]] = []

    def __call__(self) -> LocationConfig:
        override = self._settings().location
        return override if override is not None else self._default

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call `listener` whenever the location changes; returns the function that removes it."""
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def refresh(self) -> None:
        now = self()
        if now == self._announced:
            return
        self._announced = now
        for listener in tuple(self._listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception("location listener failed")
