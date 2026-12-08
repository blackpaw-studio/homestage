"""Crash-safe small-file writes: temp file in the same dir, fsync, os.replace.

`private_writer` and `write_private_bytes` make the file owner-only (0600) before any byte is
written, for credentials.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import IO

Writer = Callable[[IO[str], str], None]


def default_writer(fh: IO[str], text: str) -> None:
    fh.write(text)
    fh.flush()
    os.fsync(fh.fileno())


def atomic_write(path: Path, text: str, writer: Writer = default_writer, prefix: str = ".tmp-") -> None:
    """Replace `path` with `text`; on any failure the old file is left untouched."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=prefix, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            writer(fh, text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def atomic_write_bytes(path: Path, data: bytes, prefix: str = ".tmp-") -> None:
    """Replace `path` with `data` (creating its directory); on any failure the old file is left untouched."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=prefix, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


PRIVATE_MODE = 0o600


def private_writer(writer: Writer = default_writer) -> Writer:
    """Restrict the temp file to the owner before any secret byte is written."""

    def write(fh: IO[str], text: str) -> None:
        os.fchmod(fh.fileno(), PRIVATE_MODE)
        writer(fh, text)

    return write


def write_private_bytes(path: Path, data: bytes) -> None:
    """Atomically put `data` back at `path`, owner-only from before the first byte."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            os.fchmod(fh.fileno(), PRIVATE_MODE)
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
