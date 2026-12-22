"""Write a `Result` out, with every known secret masked: the last guard, not a licence to print one."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import quote

import yaml

from director.config import CREDS_ENV, HA_TOKEN_ENV
from director.redact import MASK
from director.setup_cli.result import Result

MIN_SECRET_LEN = 6  # shorter values ("1", "true") would mask ordinary output; no real credential is this short
_SECRET_NAME = re.compile(r"TOKEN|KEY|SECRET|PASS|PWD|CRED|AUTH", re.IGNORECASE)
_NOT_SECRET = re.compile(r"_(?:FILE|PATH|DIR|ENV|SOCK)$|^COMPOSE_|^TZ$|^(?:OLD)?PWD$", re.IGNORECASE)


def _config_secret_names(config_path: str | Path) -> set[str]:
    """The env var names the config points its secrets at; none when it cannot be read."""
    try:
        raw = yaml.safe_load(Path(config_path).read_text())
    except (OSError, ValueError, yaml.YAMLError):
        return set()
    if not isinstance(raw, dict):
        return set()
    # Each section on its own: an empty or malformed one must not hide the other's name.
    names = (section.get(key) for section, key in
             ((raw.get("ha"), "token_env"), (raw.get("map_tiles"), "key_env")) if isinstance(section, dict))
    return {name for name in names if isinstance(name, str)}


def secret_values(environ: Mapping[str, str], file_values: Mapping[str, str],
                  config_path: str | Path) -> tuple[str, ...]:
    """Everything in the env file, and each environment value whose name says it is a secret."""
    named = _config_secret_names(config_path) | {CREDS_ENV, HA_TOKEN_ENV}
    found = [value for name, value in file_values.items() if not _NOT_SECRET.search(name)]
    found += [value for name, value in environ.items()
              if name in named or (_SECRET_NAME.search(name) and not _NOT_SECRET.search(name))]
    return tuple(found)


class Masker:
    def __init__(self, secrets: Iterable[str]) -> None:
        forms = {form for secret in secrets if len(secret.strip()) >= MIN_SECRET_LEN
                 for form in (secret, secret.strip(), quote(secret.strip(), safe=""))}
        self._forms = tuple(sorted(forms, key=len, reverse=True))  # longest first: one may hold another

    def text(self, text: str) -> str:
        for form in self._forms:
            text = text.replace(form, MASK)
        return text

    def value(self, value: Any) -> Any:
        """A masked copy of JSON data: strings, keys, and numbers that spell a secret."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self.text(key): self.value(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.value(item) for item in value]
        if isinstance(value, (int, float)) and self.text(str(value)) != str(value):
            return MASK
        return value


class MaskedStream:
    """A text stream that masks each write; logging and print write a secret in one piece."""

    def __init__(self, stream: TextIO, masker: Masker) -> None:
        self._stream, self._masker = stream, masker

    def write(self, text: str) -> int:
        self._stream.write(self._masker.text(text))
        return len(text)

    def flush(self) -> None:
        self._stream.flush()


def emit(result: Result, step: str, *, as_json: bool, masker: Masker, out: TextIO, err: TextIO) -> None:
    """`--json`: exactly one object on `out`. Otherwise data goes to `out` and the problem to `err`."""
    payload = masker.value(json.loads(json.dumps(result.payload(step))))
    if as_json:
        out.write(json.dumps(payload) + "\n")
        return
    if result.ok:
        out.write(f"ok: {step}\n")
    if payload["data"]:
        out.write(json.dumps(payload["data"], indent=2) + "\n")
    if (error := payload["error"]) is not None:
        err.write(f"director setup {step}: {error['message']}\n")
        if error["fix"]:
            err.write(f"fix: {error['fix']}\n")
