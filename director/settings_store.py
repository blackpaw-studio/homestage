"""Versioned settings.json overlaid on the YAML defaults.

File shape: {version, schema: 2, settings}. A file without `schema` is v1 and is
migrated in memory at load; the file itself is only rewritten by the next save.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from director.atomic import Writer, atomic_write, default_writer
from director.config import Config
from director.settings import (
    SCHEMA,
    EffectiveSettings,
    SettingsInvalid,
    from_config,
    migrate_v1,
    parse_patch,
    to_file_dict,
    validate,
)

_LOGGER = logging.getLogger(__name__)


class StaleVersion(Exception):
    def __init__(self, current_version: int) -> None:
        super().__init__(f"settings changed elsewhere (now version {current_version})")
        self.current_version = current_version


def _to_json(version: int, settings: EffectiveSettings) -> str:
    return json.dumps({"version": version, "schema": SCHEMA, "settings": to_file_dict(settings)})


class SettingsStore:
    """In-memory current settings, persisted atomically. Not thread-safe: use from the event loop."""

    def __init__(self, path: str | Path, cfg: Config, writer: Writer = default_writer) -> None:
        self._path = Path(path)
        self._cfg = cfg
        self._writer = writer
        self._defaults = from_config(cfg)
        self._version, self._settings = self._load()

    @property
    def version(self) -> int:
        return self._version

    def current(self) -> EffectiveSettings:
        """The settings provider handed to the Runner and Remuxer."""
        return self._settings

    def save(self, expected_version: int, settings: EffectiveSettings) -> int:
        """Persist already-validated settings; raise StaleVersion if based on an old version."""
        if expected_version != self._version:
            raise StaleVersion(self._version)
        version = self._version + 1
        atomic_write(self._path, _to_json(version, settings), self._writer, prefix=".settings-")
        self._version, self._settings = version, settings
        return version

    def _load(self) -> tuple[int, EffectiveSettings]:
        try:
            text = self._path.read_text()
        except FileNotFoundError:
            return 0, self._defaults
        except OSError as exc:
            return self._fallback(f"cannot read ({exc})")
        try:
            raw = json.loads(text)
            if not isinstance(raw, dict):
                raise ValueError("not an object")
            version = raw.get("version")
            if not isinstance(version, int) or isinstance(version, bool) or version < 0:
                raise ValueError("version must be a non-negative integer")
            return version, self._parse_settings(raw)
        except (ValueError, SettingsInvalid) as exc:  # SettingsInvalid and JSONDecodeError are ValueErrors
            return self._fallback(str(exc))

    def _parse_settings(self, raw: dict) -> EffectiveSettings:
        if "schema" not in raw:
            return migrate_v1(raw.get("settings"), self._cfg)
        if raw["schema"] != SCHEMA:
            raise ValueError(f"unsupported schema {raw['schema']!r}")
        return validate(parse_patch(raw.get("settings")), self._cfg, {}, None)

    def _fallback(self, why: str) -> tuple[int, EffectiveSettings]:
        _LOGGER.warning("ignoring settings file %s (%s); using the config file's values", self._path, why)
        return 0, self._defaults
