"""The home location (lat, lon, timezone): the YAML default, overridable from the web settings."""

from __future__ import annotations

from collections.abc import Callable

from director.config import Config, LocationConfig
from director.settings import EffectiveSettings

LocationSource = Callable[[], LocationConfig]


def effective_location(cfg: Config, settings: EffectiveSettings) -> LocationConfig:
    """The settings override when one is set, otherwise the YAML location."""
    return settings.location if settings.location is not None else cfg.location
