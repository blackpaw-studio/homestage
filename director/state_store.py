"""Persists dismissals (per-activation suppressions and skip-until-midnight) and the last show,
so a restart doesn't replay what a person dismissed.

Parsing is best effort per field: a bad entry costs only itself. A v2 file's
`backoff_until` loads once as `skip_until` (it was the global backoff); saves never
write the legacy fields.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from director.atomic import Writer, atomic_write, default_writer
from director.evaluator import Suppression

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class LastShow:
    ended_at: datetime
    reason: str
    rule_id: str | None = None
    source_id: str | None = None


@dataclass(frozen=True)
class Persisted:
    suppressions: tuple[Suppression, ...] = ()
    skip_until: datetime | None = None
    last_show: LastShow | None = None


def _aware(value: object, what: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{what} is not a string")
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError(f"{what} has no timezone")
    return moment


def _optional_str(raw: dict, key: str) -> str | None:
    value = raw.get(key)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{key} is not a string")
    return value


def _parse_last_show(raw: object) -> LastShow | None:
    if raw is None:
        return None
    try:
        if not isinstance(raw, dict) or not isinstance(raw.get("reason"), str):
            raise ValueError("not {ended_at, reason}")
        return LastShow(_aware(raw.get("ended_at"), "ended_at"), raw["reason"],
                        _optional_str(raw, "rule_id"), _optional_str(raw, "source_id"))
    except (ValueError, TypeError) as exc:
        _LOGGER.warning("ignoring bad last_show in state file (%s)", exc)
        return None


def _parse_suppression(raw: object) -> Suppression:
    if not isinstance(raw, dict) or not isinstance(raw.get("rule_id"), str):
        raise ValueError("not {rule_id, activation_start, expires_at}")
    return Suppression(raw["rule_id"], _aware(raw.get("activation_start"), "activation_start"),
                       _aware(raw.get("expires_at"), "expires_at"))


def _parse_suppressions(raw: object) -> tuple[Suppression, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        _LOGGER.warning("ignoring bad suppressions in state file (not a list)")
        return ()
    parsed = []
    for entry in raw:
        try:
            parsed.append(_parse_suppression(entry))
        except (ValueError, TypeError) as exc:
            _LOGGER.warning("ignoring a bad suppression in state file (%s)", exc)
    return tuple(parsed)


def _parse_skip(raw: dict) -> datetime | None:
    key = "skip_until" if "skip_until" in raw else "backoff_until"  # v2 files: the global backoff
    value = raw.get(key)
    if value is None:
        return None
    try:
        return _aware(value, key)
    except (ValueError, TypeError) as exc:
        _LOGGER.warning("ignoring bad %s in state file (%s)", key, exc)
        return None


def _parse(raw: object) -> Persisted:
    if not isinstance(raw, dict):
        raise ValueError("state is not an object")
    return Persisted(
        suppressions=_parse_suppressions(raw.get("suppressions")),
        skip_until=_parse_skip(raw),
        last_show=_parse_last_show(raw.get("last_show")),
    )


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()


class StateStore:
    """JSON file store. Writes go to a temp file then os.replace, so they're atomic."""

    def __init__(self, path: str | Path, writer: Writer = default_writer) -> None:
        self._path = Path(path)
        self._writer = writer

    def load(self) -> Persisted:
        try:
            text = self._path.read_text()
        except FileNotFoundError:
            return Persisted()
        except OSError as exc:
            _LOGGER.warning("cannot read state file %s (%s); starting empty", self._path, exc)
            return Persisted()
        try:
            return _parse(json.loads(text))
        except (ValueError, TypeError) as exc:
            _LOGGER.warning("corrupt state file %s (%s); starting empty", self._path, exc)
            return Persisted()

    def save(self, state: Persisted) -> None:
        show = state.last_show
        text = json.dumps({
            "suppressions": [
                {"rule_id": s.rule_id, "activation_start": _iso(s.activation_start), "expires_at": _iso(s.expires_at)}
                for s in state.suppressions
            ],
            "skip_until": _iso(state.skip_until),
            "last_show": None if show is None else {
                "ended_at": _iso(show.ended_at), "reason": show.reason,
                "rule_id": show.rule_id, "source_id": show.source_id,
            },
        })
        atomic_write(self._path, text, self._writer, prefix=".state-")
