"""The weather settings: which provider feeds the built-in rain, and the Pirate Weather key (a secret)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

Provider = Literal["auto", "open-meteo"]
DEFAULT_PROVIDER: Provider = "auto"
KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
KEY_HELP = "must be 8 to 128 letters, digits, hyphens or underscores"
KEY_HINT_CHARS = 4


@dataclass(frozen=True)
class WeatherSettings:
    """`auto` is Pirate Weather when a key is set, else Open-Meteo. The key never shows in a repr, a log or an API
    response (see `key_hint`, the one thing the wire shape reveals)."""

    provider: Provider = DEFAULT_PROVIDER
    pirate_weather_key: str | None = field(default=None, repr=False)

    @property
    def is_default(self) -> bool:
        return self.provider == DEFAULT_PROVIDER and self.pirate_weather_key is None

    @property
    def uses_pirate(self) -> bool:
        return self.provider == "auto" and self.pirate_weather_key is not None

    @property
    def key_hint(self) -> str | None:
        key = self.pirate_weather_key
        return None if key is None else key[-KEY_HINT_CHARS:]


def check_key(key: str) -> str | None:
    """None when `key` has the shape of a Pirate Weather key; the message never echoes it."""
    return None if KEY_PATTERN.fullmatch(key) else KEY_HELP
