"""What a `setup` command returns or raises, and the exit codes.

JSON (one object on stdout under `--json`):
    {"schema": 1, "step": "ha.check", "ok": false, "data": {},
     "error": {"code": "...", "message": "...", "fix": "..."}}
`error` is null when `ok`. Exit codes:
    0  ok, including "nothing to change" (`data.changed: false`)
    2  the user or the config has to change something; `fix` says what (required)
    3  something `setup` depends on is unreachable; `fix` required
    1  a bug

A command returns `Result.success(data)`, or `Result.failure(...)` when it has data to report beside the
failure (doctor). Anywhere deeper, raise `UserError` or `UnreachableError`: the CLI turns it into the result.
`data` must be JSON-serialisable. Never put a credential in `data`, `message` or `fix`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

SCHEMA = 1
EXIT_OK = 0
EXIT_BUG = 1
EXIT_USER = 2
EXIT_UNREACHABLE = 3


@dataclass(frozen=True)
class Problem:
    code: str  # stable snake_case, for the agent to branch on
    message: str
    fix: str | None = None  # text the agent can relay to the user verbatim


@dataclass(frozen=True)
class Result:
    exit_code: int = EXIT_OK
    data: Mapping[str, Any] = field(default_factory=dict)
    error: Problem | None = None

    def __post_init__(self) -> None:
        if self.exit_code not in (EXIT_OK, EXIT_BUG, EXIT_USER, EXIT_UNREACHABLE):
            raise ValueError(f"unknown exit code {self.exit_code}")
        if (self.exit_code == EXIT_OK) != (self.error is None):
            raise ValueError("a result has an error exactly when its exit code is not 0")
        if self.exit_code in (EXIT_USER, EXIT_UNREACHABLE) and not (self.error and self.error.fix):
            raise ValueError(f"exit {self.exit_code} needs a fix")

    @property
    def ok(self) -> bool:
        return self.exit_code == EXIT_OK

    @classmethod
    def success(cls, data: Mapping[str, Any] | None = None) -> Result:
        return cls(data=data or {})

    @classmethod
    def failure(cls, exit_code: int, code: str, message: str, fix: str | None = None,
                data: Mapping[str, Any] | None = None) -> Result:
        return cls(exit_code, data or {}, Problem(code, message, fix))

    @classmethod
    def not_implemented(cls, step: str) -> Result:
        return cls.failure(EXIT_BUG, "not_implemented", f"`setup {step.replace('.', ' ')}` is not implemented yet")

    def payload(self, step: str) -> dict[str, Any]:
        return {"schema": SCHEMA, "step": step, "ok": self.ok, "data": dict(self.data),
                "error": None if self.error is None else asdict(self.error)}


class SetupError(Exception):
    """A failure with a known exit code; raise one of the subclasses."""

    exit_code = EXIT_BUG

    def __init__(self, code: str, message: str, fix: str) -> None:
        super().__init__(message)
        self.code, self.message, self.fix = code, message, fix

    def result(self) -> Result:
        return Result.failure(self.exit_code, self.code, self.message, self.fix)


class UserError(SetupError):
    """Exit 2: input or configuration the user has to change."""

    exit_code = EXIT_USER


class UnreachableError(SetupError):
    """Exit 3: a dependency (director, Home Assistant, receiver) cannot be reached."""

    exit_code = EXIT_UNREACHABLE
