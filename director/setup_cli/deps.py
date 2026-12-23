"""The boundaries a `setup` command may touch, injected so tests replace them.

`cli` hands each command a `Deps` whose `environ` already has the `--env-file` entries under the process
environment: read secrets from `deps.environ`, never `os.environ`.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import aiohttp

import director
from director.airplay_info import AirPlayInfo
from director.clock import Clock, SystemClock
from director.ha_connect import WsConnector
from director.interfaces import Address, host_addresses
from director.receiver_pyatv import Found, PyatvReceivers
from director.setup_cli.multicast import send_mdns_query

HTTP_TIMEOUT_S = 30.0
PROCESS_TIMEOUT_S = 30.0


class Http(Protocol):
    """The part of `aiohttp.ClientSession` commands use: `async with deps.http.get(url) as response`."""

    def request(self, method: str, url: str, **kwargs: Any) -> Any: ...
    def get(self, url: str, **kwargs: Any) -> Any: ...
    def post(self, url: str, **kwargs: Any) -> Any: ...
    def put(self, url: str, **kwargs: Any) -> Any: ...


class Receivers(Protocol):
    async def discover(self) -> list[Found]: ...
    async def scan_ip(self, ip: str) -> Found | None: ...


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    stdout: str
    stderr: str


# Runs argv (no shell) with captured output. FileNotFoundError: no such program; TimeoutError: killed.
RunProcess = Callable[[Sequence[str]], Awaitable[ProcessResult]]


@dataclass(frozen=True)
class Deps:
    environ: Mapping[str, str]
    clock: Clock
    http: Http
    ws_connect: Callable[[str], Awaitable[Any]]  # an HA websocket, as `HaClient` takes it
    host_addresses: Callable[[], Sequence[Address]]
    receivers: Receivers
    run_process: RunProcess
    multicast_probe: Callable[[], None]  # raises OSError when an mDNS query cannot be sent
    platform: str  # sys.platform: "linux", "darwin", ...
    repo_root: Path  # the directory holding the `director` package: the checkout, or /app in the image


class LazySession:
    """One aiohttp session, opened on first use inside the running loop; close() when the command ends."""

    def __init__(self) -> None:
        self._session: aiohttp.ClientSession | None = None

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT_S))
        return self._session.request(method, url, **kwargs)

    def get(self, url: str, **kwargs: Any) -> Any:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Any:
        return self.request("POST", url, **kwargs)

    def put(self, url: str, **kwargs: Any) -> Any:
        return self.request("PUT", url, **kwargs)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()


async def run_process(argv: Sequence[str], timeout_s: float = PROCESS_TIMEOUT_S) -> ProcessResult:
    process = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout_s)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    return ProcessResult(process.returncode, out.decode(errors="replace"), err.decode(errors="replace"))


def default_deps(environ: Mapping[str, str]) -> Deps:
    """The real boundaries. The caller closes `http` and `ws_connect`."""
    http = LazySession()
    return Deps(environ=dict(environ), clock=SystemClock(), http=http, ws_connect=WsConnector(),
                host_addresses=host_addresses, receivers=PyatvReceivers(info=AirPlayInfo(http).fetch),
                run_process=run_process, multicast_probe=send_mdns_query, platform=sys.platform,
                repo_root=Path(director.__file__).resolve().parents[1])
