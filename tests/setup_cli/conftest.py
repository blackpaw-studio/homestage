"""Shared fixtures for `director setup` tests: fake boundaries and a CLI runner.

`make_deps(**overrides)` builds a `Deps` whose boundaries all raise when touched, so a test only
supplies what its command should use. `setup_cli(*argv, deps=...)` runs the real CLI entry point in the
caller's event loop (so an aiohttp test server can share it) and returns a `Run`.
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from director.setup_cli.cli import run_cli
from director.setup_cli.deps import Deps
from tests.fakes import FakeClock


class Untouched:
    """A boundary the test did not supply: any use of it is a failure."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, attr: str) -> Any:
        raise AssertionError(f"unexpected use of deps.{self._name}.{attr}")

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"unexpected call of deps.{self._name}")


@dataclass(frozen=True)
class Run:
    code: int
    out: str
    err: str

    @property
    def json(self) -> dict[str, Any]:
        """The one JSON object on stdout; fails if stdout holds anything else."""
        return json.loads(self.out)


@pytest.fixture(autouse=True)
def _clean_cwd(tmp_path, monkeypatch):
    """The CLI's default --config and .env are relative: never read the checkout's own."""
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def make_deps(tmp_path):
    def make(**overrides: Any) -> Deps:
        fields: dict[str, Any] = {
            "environ": {},
            "clock": FakeClock(datetime(2026, 1, 1, tzinfo=timezone.utc)),
            "http": Untouched("http"),
            "ws_connect": Untouched("ws_connect"),
            "host_addresses": Untouched("host_addresses"),
            "receivers": Untouched("receivers"),
            "run_process": Untouched("run_process"),
            "multicast_probe": Untouched("multicast_probe"),
            "platform": "linux",
            "repo_root": Path(tmp_path),
        }
        return Deps(**{**fields, **overrides})

    return make


@pytest.fixture
def setup_cli(make_deps):
    async def run(*argv: str, deps: Deps | None = None) -> Run:
        out, err = io.StringIO(), io.StringIO()
        code = await run_cli(list(argv), deps or make_deps(), stdout=out, stderr=err)
        return Run(code, out.getvalue(), err.getvalue())

    return run
