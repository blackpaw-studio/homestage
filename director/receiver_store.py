"""The receiver the setup wizard paired: `<data>/receiver.json` plus `<data>/airplay-creds` (0600).

The record holds only public facts (address, mDNS service record, names); the credentials
live in their own file, readable only by the director, and never appear in a log line.
The data dir counts as configured only when both files are present and valid.
"""

from __future__ import annotations

import ipaddress
import json
import logging
from pathlib import Path

from pydantic import BaseModel, ConfigDict, StrictStr, field_validator

from director.atomic import Writer, atomic_write, default_writer, private_writer, read_bytes, write_private_bytes
from director.config import (
    DEFAULT_CLIENT_NAME,
    AirPlayServiceConfig,
    Credentials,
    lan_bind_ip,
    validate_client_name,
)

_LOGGER = logging.getLogger(__name__)

RECORD_FILE = "receiver.json"
CREDS_FILE = "airplay-creds"
CREDS_MODE = 0o600


class ReceiverRecord(BaseModel):
    """What receiver.json holds. There is deliberately no credentials field."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: StrictStr
    ip: StrictStr
    airplay_service: AirPlayServiceConfig
    client_name: StrictStr = DEFAULT_CLIENT_NAME
    bind_ip: StrictStr

    _client_name_valid = field_validator("client_name")(validate_client_name)

    @field_validator("ip")
    @classmethod
    def _valid_ip(cls, value: str) -> str:
        ipaddress.ip_address(value)
        return value

    @field_validator("bind_ip")
    @classmethod
    def _lan_ip(cls, value: str) -> str:
        return lan_bind_ip(value)

    @property
    def model(self) -> str | None:
        return self.airplay_service.properties.get("model")


def _read(path: Path) -> str | None:
    try:
        return path.read_text()
    except FileNotFoundError:
        return None


def save(data_dir: Path, record: ReceiverRecord, credentials: Credentials,
         writer: Writer = default_writer) -> None:
    """Write the credentials, then the record. On any failure both old files are left as they were."""
    data_dir = Path(data_dir)
    creds_path, record_path = data_dir / CREDS_FILE, data_dir / RECORD_FILE
    previous = read_bytes(creds_path)  # bytes: unreadable old creds must not block the save that replaces them
    atomic_write(creds_path, credentials.reveal() + "\n", private_writer(writer))
    try:
        atomic_write(record_path, json.dumps(record.model_dump(), indent=2) + "\n", writer)
    except BaseException:
        _restore_creds(creds_path, previous)
        raise


def _restore_creds(path: Path, previous: bytes | None) -> None:
    try:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            write_private_bytes(path, previous)
    except OSError as exc:
        _LOGGER.error("could not restore %s after a failed save: %s", CREDS_FILE, exc.strerror)


def load(data_dir: Path) -> tuple[ReceiverRecord, Credentials] | None:
    """The saved receiver and its credentials, or None (with a logged reason) when unconfigured."""
    data_dir = Path(data_dir)
    try:
        raw_record = _read(data_dir / RECORD_FILE)
        raw_creds = _read(data_dir / CREDS_FILE)
    except (OSError, UnicodeDecodeError) as exc:
        _LOGGER.warning("cannot read the saved receiver: %s", type(exc).__name__)
        return None
    if raw_record is None and raw_creds is None:
        return None
    if raw_record is None or raw_creds is None:
        missing = RECORD_FILE if raw_record is None else CREDS_FILE
        _LOGGER.warning("saved receiver is incomplete (%s missing); set it up again", missing)
        return None
    if not raw_creds.strip():
        _LOGGER.warning("%s is empty; set the receiver up again", CREDS_FILE)
        return None
    try:
        record = ReceiverRecord.model_validate(json.loads(raw_record))
    except ValueError as exc:  # bad JSON or a ValidationError
        _LOGGER.warning("%s is invalid (%s); set the receiver up again", RECORD_FILE, type(exc).__name__)
        return None
    return record, Credentials(raw_creds.strip())
