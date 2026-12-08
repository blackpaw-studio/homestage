"""The paired Apple TVs: `<data>/apple_tvs.json` plus `<data>/apple-tv-creds/<id>.json` (0600, dir 0700).

The library holds only public facts (names, addresses, pyatv identifiers, which protocols are
paired, the apps seen playing). Each device's credentials live in their own owner-only file,
are never returned by the API and never logged. A save writes the credentials first and then
the library, and puts the old credentials back if the library write fails; a remove drops the
record first and then the credentials. At most MAX_DEVICES devices.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, StringConstraints, ValidationError, field_validator

from director.atomic import Writer, atomic_write, default_writer, private_writer, read_bytes, write_private_bytes
from director.config import Credentials
from director.rules import BundleId, SlugId

_LOGGER = logging.getLogger(__name__)

LIBRARY_FILE = "apple_tvs.json"
CREDS_DIR = "apple-tv-creds"
DIR_MODE = 0o700
MAX_DEVICES = 5
MAX_RECENT_APPS = 20
MAX_IDENTIFIERS = 8
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

DeviceName = Annotated[StrictStr, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
AppName = Annotated[StrictStr, StringConstraints(max_length=120)]
Identifier = Annotated[StrictStr, StringConstraints(min_length=1, max_length=128)]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Paired(_Model):
    airplay: StrictBool
    companion: StrictBool


class RecentApp(_Model):
    """An MRP app id seen playing (the probe: it can differ from the Companion app list's id)."""

    bundle_id: BundleId
    name: AppName | None = None


class AppleTv(_Model):
    """One library entry. There is deliberately no credentials field."""

    id: SlugId
    name: DeviceName
    model: Annotated[StrictStr, StringConstraints(max_length=120)] | None = None
    identifiers: tuple[Identifier, ...] = Field(default=(), max_length=MAX_IDENTIFIERS)
    address: StrictStr
    paired: Paired
    recent_apps: tuple[RecentApp, ...] = Field(default=(), max_length=MAX_RECENT_APPS)

    @field_validator("address")
    @classmethod
    def _valid_ip(cls, value: str) -> str:
        ipaddress.ip_address(value)
        return value


class _LibraryFile(_Model):
    devices: tuple[AppleTv, ...] = Field(default=(), max_length=MAX_DEVICES)


@dataclass(frozen=True)
class Library:
    devices: tuple[AppleTv, ...] = ()

    def get(self, device_id: str) -> AppleTv | None:
        return next((d for d in self.devices if d.id == device_id), None)

    @property
    def ids(self) -> frozenset[str]:
        return frozenset(d.id for d in self.devices)


@dataclass(frozen=True)
class AppleTvCreds:
    """AirPlay (now playing) and, when paired, Companion (the app list). Both redact their repr."""

    airplay: Credentials
    companion: Credentials | None = None


class TooMany(Exception):
    """Adding a device past MAX_DEVICES (HTTP 409 too_many)."""


class AppleTvStore:
    """The library on disk and in memory. Every change writes through and returns the new Library."""

    def __init__(self, data_dir: Path, writer: Writer = default_writer) -> None:
        self._dir = Path(data_dir)
        self._writer = writer
        self._library = _load(self._dir)

    @property
    def library(self) -> Library:
        return self._library

    def creds(self, device_id: str) -> AppleTvCreds | None:
        """The device's credentials, or None when missing or unreadable (it then needs re-pairing)."""
        path = self._creds_path(device_id)
        try:
            raw = json.loads(path.read_text())
            airplay, companion = raw["airplay"], raw.get("companion")
            if not isinstance(airplay, str) or not airplay or not (companion is None or isinstance(companion, str)):
                raise ValueError("bad credentials shape")
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            _LOGGER.warning("credentials for Apple TV %s are unreadable (%s)", device_id, type(exc).__name__)
            return None
        return AppleTvCreds(Credentials(airplay), Credentials(companion) if companion else None)

    def save_device(self, device: AppleTv, creds: AppleTvCreds) -> Library:
        """Add or replace `device`. Credentials first, then the library; a failure leaves both as they were."""
        replacing = self._library.get(device.id) is not None
        if not replacing and len(self._library.devices) >= MAX_DEVICES:
            raise TooMany(device.id)
        devices = tuple(device if d.id == device.id else d for d in self._library.devices)
        library = Library(devices if replacing else (*devices, device))
        path = self._creds_path(device.id)
        self._private_dir()
        previous = read_bytes(path)
        atomic_write(path, _creds_json(creds), private_writer(self._writer))
        try:
            self._write_library(library)
        except BaseException:
            _restore(path, previous)
            raise
        self._library = library
        return library

    def remove(self, device_id: str) -> Library:
        """Drop the record, then the credentials. Idempotent."""
        if self._library.get(device_id) is not None:
            library = Library(tuple(d for d in self._library.devices if d.id != device_id))
            self._write_library(library)
            self._library = library
        try:
            self._creds_path(device_id).unlink(missing_ok=True)
        except OSError as exc:
            _LOGGER.error("could not delete credentials for Apple TV %s (%s)", device_id, exc.strerror)
        return self._library

    def note_app(self, device_id: str, bundle_id: str, name: str | None) -> Library:
        """Put an app seen playing first in the device's recent apps (at most MAX_RECENT_APPS)."""
        device = self._library.get(device_id)
        try:
            app = RecentApp(bundle_id=bundle_id, name=(name or None) and name[:120])
        except ValidationError:
            return self._library
        if device is None or (device.recent_apps and device.recent_apps[0] == app):
            return self._library
        rest = tuple(a for a in device.recent_apps if a.bundle_id != bundle_id)
        updated = device.model_copy(update={"recent_apps": (app, *rest)[:MAX_RECENT_APPS]})
        library = Library(tuple(updated if d.id == device_id else d for d in self._library.devices))
        self._write_library(library)
        self._library = library
        return library

    # ---- files ----------------------------------------------------------------------------------

    def _creds_path(self, device_id: str) -> Path:
        if not _SLUG.fullmatch(device_id):  # a slug, so the path can never leave the creds directory
            raise ValueError("not a device id")
        return self._dir / CREDS_DIR / f"{device_id}.json"

    def _private_dir(self) -> None:
        creds_dir = self._dir / CREDS_DIR
        creds_dir.mkdir(parents=True, exist_ok=True, mode=DIR_MODE)
        os.chmod(creds_dir, DIR_MODE)

    def _write_library(self, library: Library) -> None:
        data = {"devices": [d.model_dump(mode="json") for d in library.devices]}
        atomic_write(self._dir / LIBRARY_FILE, json.dumps(data, indent=2) + "\n", self._writer)


def _creds_json(creds: AppleTvCreds) -> str:
    companion = None if creds.companion is None else creds.companion.reveal()
    return json.dumps({"airplay": creds.airplay.reveal(), "companion": companion}) + "\n"


def _restore(path: Path, previous: bytes | None) -> None:
    try:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            write_private_bytes(path, previous)
    except OSError as exc:
        _LOGGER.error("could not restore Apple TV credentials after a failed save: %s", exc.strerror)


def _load(data_dir: Path) -> Library:
    path = data_dir / LIBRARY_FILE
    try:
        raw = path.read_text()
    except FileNotFoundError:
        return Library()
    except (OSError, UnicodeDecodeError) as exc:
        _LOGGER.warning("cannot read %s (%s); starting with no Apple TVs", LIBRARY_FILE, type(exc).__name__)
        return Library()
    try:
        parsed = _LibraryFile.model_validate(json.loads(raw))
    except ValueError as exc:  # bad JSON or a ValidationError
        _LOGGER.warning("%s is invalid (%s); starting with no Apple TVs", LIBRARY_FILE, type(exc).__name__)
        return Library()
    ids = [d.id for d in parsed.devices]
    if len(set(ids)) != len(ids):
        _LOGGER.warning("%s repeats a device id; starting with no Apple TVs", LIBRARY_FILE)
        return Library()
    return Library(parsed.devices)
