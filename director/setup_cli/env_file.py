"""`.env` as data, never a shell: nothing is expanded or executed.

Compose quoting, one entry per line: `KEY=value` (optionally after `export `). Unquoted values are trimmed
and end at ` #`. Single quotes are literal apart from `\'`. Double quotes understand `\n \r \t \\ \"`.
`$` is always literal (no interpolation). A `KEY` with no `=` is Compose's pass-through and is skipped.
Errors name the line number only: any line may hold a secret.
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import IO

from director.atomic import PRIVATE_MODE, Writer, atomic_write, default_writer
from director.config import ConfigError

_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")
_EXPORT = re.compile(r"^export\s+")
_SINGLE = re.compile(r"'((?:\\'|[^'])*)'")
_DOUBLE = re.compile(r'"((?:\\.|[^"\\])*)"')
_COMMENT = re.compile(r"\s#")
_AFTER_QUOTE = re.compile(r"\s*(?:#.*)?")
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"'}


class EnvFileError(ConfigError):
    """The file cannot be read or has a line that is not an entry."""


def _unescape(text: str) -> str:
    return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m[1], m[0]), text)


def _value(raw: str) -> str | None:
    """The value written after `=`, or None when its quoting is broken."""
    text = raw.strip()
    if not text.startswith(("'", '"')):
        comment = _COMMENT.search(raw)
        return (raw if comment is None else raw[:comment.start()]).strip()
    quoted = (_SINGLE if text[0] == "'" else _DOUBLE).match(text)
    if quoted is None or not _AFTER_QUOTE.fullmatch(text, quoted.end()):
        return None
    return quoted[1].replace("\\'", "'") if text[0] == "'" else _unescape(quoted[1])


def parse_env(text: str) -> dict[str, str]:
    """The entries in `text`; a repeated key's last value wins."""
    entries: dict[str, str] = {}
    for number, line in enumerate(text.removeprefix("\ufeff").split("\n"), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, separator, raw = _EXPORT.sub("", stripped, count=1).partition("=")
        key = key.strip()
        value = _value(raw)
        if not _KEY.fullmatch(key) or value is None:
            raise EnvFileError(f"line {number} of the env file is not a KEY=value entry")
        if separator:
            entries[key] = value
    return entries


def _read_text(path: Path) -> str | None:
    """The file exactly as stored (line endings kept), None when there is none."""
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        reason = getattr(exc, "strerror", None) or "not UTF-8 text"
        raise EnvFileError(f"cannot read env file {path}: {reason}") from None


def read_env_file(path: str | Path) -> dict[str, str]:
    """The file's entries; {} when it does not exist."""
    return parse_env(_read_text(Path(path)) or "")


def merge_env(file_values: Mapping[str, str], environ: Mapping[str, str]) -> dict[str, str]:
    """A new mapping: `environ` over the file, so an existing variable wins, even when empty."""
    return {**file_values, **environ}


def _with_mode(mode: int) -> Writer:
    """Set the temp file's mode before any secret byte is written."""

    def write(fh: IO[str], text: str) -> None:
        os.fchmod(fh.fileno(), mode)
        default_writer(fh, text)

    return write


def add_missing_keys(path: str | Path, keys: Iterable[str]) -> tuple[str, ...]:
    """Append `KEY=` for each key the file lacks and return those added.

    Existing bytes are never changed and nothing is written when nothing is missing. A new file is 0600; a
    rewritten one keeps its owner bits and loses the rest. A symlink is followed, so its target gets the keys
    and the link stays."""
    target = Path(path).resolve()
    text = _read_text(target) or ""
    present = parse_env(text)
    missing = tuple(key for key in dict.fromkeys(keys) if key not in present)
    if missing:
        separator = "" if not text or text.endswith("\n") else "\n"
        added = "".join(f"{key}=\n" for key in missing)
        mode = stat.S_IMODE(target.stat().st_mode) & PRIVATE_MODE if target.exists() else PRIVATE_MODE
        atomic_write(target, f"{text}{separator}{added}", writer=_with_mode(mode))
    return missing
