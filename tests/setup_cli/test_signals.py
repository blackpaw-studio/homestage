"""SIGTERM stops a step the way Ctrl-C does: its cleanup runs before the process exits."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
from pathlib import Path

import pytest
import yaml

from director.setup_cli.cli import main

INTERFACES = {"fixed": "192.168.4.15", "recommended": None, "addresses": []}
GIVE_UP_S = 1.0  # only reached when the signal did not stop the step


class Reply:
    status = 200

    def __init__(self, body) -> None:
        self._body = body

    async def json(self, content_type=None):
        return self._body


class SignalledDirector:
    """An `Http` whose PIN request is answered by SIGTERM to this process."""

    def __init__(self) -> None:
        self.paths: list[str] = []

    @contextlib.asynccontextmanager
    async def request(self, method: str, url: str, **_kwargs):
        path = url.partition("/api/receiver")[2]
        self.paths.append(path)
        if path == "/pair/finish":
            os.kill(os.getpid(), signal.SIGTERM)
            await asyncio.wait_for(asyncio.Event().wait(), GIVE_UP_S)
        yield Reply(INTERFACES if path == "/interfaces" else {})


@pytest.fixture
def _survive_sigterm():
    """Without a handler of its own, a `setup` that ignores SIGTERM would take pytest down with it."""
    before = signal.signal(signal.SIGTERM, lambda *_: None)
    yield
    signal.signal(signal.SIGTERM, before)


def test_sigterm_during_pair_finish_cancels_the_pairing(_survive_sigterm, make_deps, capsys):
    Path("director.yaml").write_text(yaml.safe_dump({
        "hls": {}, "api": {"bind_ip": "127.0.0.1"}, "location": {"lat": 1, "lon": 1, "tz": "UTC"},
        "state_path": "state.json"}))
    session = Path("setup-session.json")
    session.write_text(json.dumps({"session_id": "session-0", "receiver": "AA:BB"}))
    director = SignalledDirector()

    code = main(["pair", "finish", "--pin", "1234", "--config", "director.yaml"], make_deps(http=director))

    assert code == 128 + signal.SIGTERM
    assert director.paths == ["/interfaces", "/pair/finish", "/pair/cancel"]
    assert not session.exists()
