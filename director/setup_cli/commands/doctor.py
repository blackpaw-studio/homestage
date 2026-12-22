"""`setup doctor`: check the whole install and say how to fix what fails.

Every check runs; one that depends on a failed one is skipped. `data.checks` is a list of
`{id, status: pass|fail|skip, message, fix}`. Exit 2 if any failure is the user's to change, else 3 if
anything failed. Only `--play` starts a show: one minute on the receiver.
"""

from __future__ import annotations

import argparse
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from director.config import Config, ConfigError, load_config
from director.preflight import check_runtime
from director.setup_cli.deps import Deps
from director.setup_cli.director_api import ApiResponse, DirectorApi
from director.setup_cli.ha_probe import probe
from director.setup_cli.parser import add_command
from director.setup_cli.result import EXIT_OK, EXIT_UNREACHABLE, EXIT_USER, Result, SetupError

NAME = "doctor"

PLAY_MINUTES = 1
PLAY_TIMEOUT_S = 60.0  # no longer than the show itself
POLL_S = 1.0

PAIR_FIX = "run `setup receivers scan`, then `setup pair start --receiver <id>`"
REACH_FIX = ("check the receiver is on and on the same network as this host; on macOS allow the director under "
             "System Settings > Privacy & Security > Local Network; if the receiver's address changed, pair it again")
PLAY_FIX = "check that the source plays in the web UI and see the director log, then run `setup doctor --play` again"
PLAY_REFUSALS = {
    "no_source": ("there is nothing to play yet", "add a card from the Gallery in the web UI, then run this again"),
    "receiver_not_ready": ("the director has no receiver ready",
                           "finish or cancel pairing in the web UI, or " + PAIR_FIX),
}


@dataclass(frozen=True)
class Check:
    id: str
    status: str
    message: str
    fix: str | None = None
    exit_code: int = EXIT_OK  # what a failure counts as

    def payload(self) -> dict[str, Any]:
        return {"id": self.id, "status": self.status, "message": self.message, "fix": self.fix}


def _pass(check_id: str, message: str) -> Check:
    return Check(check_id, "pass", message)


def _skip(check_id: str, message: str) -> Check:
    return Check(check_id, "skip", message)


def _fail(check_id: str, message: str, fix: str, exit_code: int = EXIT_USER) -> Check:
    return Check(check_id, "fail", message, fix, exit_code)


def register(subparsers) -> None:
    parser = add_command(subparsers, NAME, "check the whole install")
    parser.add_argument("--play", action="store_true", help="play for one minute if nothing is playing")


async def _guard(check_id: str, check: Callable[[], Awaitable[Check]]) -> Check:
    """A dependency that fails fails its own check, not the run."""
    try:
        return await check()
    except SetupError as exc:
        return _fail(check_id, exc.message, exc.fix, exc.exit_code)


def _unexpected(check_id: str, path: str, reply: ApiResponse) -> Check:
    return _fail(check_id, f"the director answered {path} with HTTP {reply.status}",
                 "check that api.port is the running HomeStage director's and that it is up to date",
                 EXIT_UNREACHABLE)


def _ok_object(reply: ApiResponse) -> bool:
    return reply.status == 200 and isinstance(reply.body, dict)


def _config(path: str) -> tuple[Check, Config | None]:
    try:
        cfg = load_config(path)
    except ConfigError as exc:
        return _fail("config", str(exc), f"correct what the message names in {path}, or run `setup init`"), None
    return _pass("config", f"{path} is valid"), cfg


def _runtime(cfg: Config, deps: Deps) -> Check:
    problems = check_runtime(cfg, [address.ip for address in deps.host_addresses()])
    if problems:
        return _fail("runtime", "; ".join(problems), "correct the paths or addresses named in the director config")
    return _pass("runtime", "paths are writable and bind addresses belong to this host")


async def _ha(cfg: Config, deps: Deps) -> Check:
    if cfg.ha is None:
        return _skip("ha", "Home Assistant is not configured")
    report = await probe(cfg.ha, deps.environ.get(cfg.ha.token_env), deps.ws_connect)
    return _pass("ha", f"Home Assistant {report.version or '(unknown version)'}, {len(report.calendars)} calendars")


async def _director(api: DirectorApi) -> Check:
    reply = await api.request("GET", "/healthz")
    if not _ok_object(reply) or reply.body.get("ok") is not True:
        return _unexpected("director", "/healthz", reply)
    return _pass("director", f"the director answers at {api.base_url}")


async def _receiver(api: DirectorApi) -> tuple[Check, dict[str, Any] | None]:
    """The paired check, and the receiver's description when there is one."""
    reply = await api.request("GET", "/api/receiver")
    if not _ok_object(reply):
        return _unexpected("receiver_paired", "/api/receiver", reply), None
    if not reply.body.get("configured"):
        return _fail("receiver_paired", "no receiver is paired", PAIR_FIX), None
    return _pass("receiver_paired", "a receiver is paired"), reply.body


async def _reachable(api: DirectorApi, receiver: dict[str, Any]) -> Check:
    """Asks the director to scan, so a block on its own process (macOS Local Network) shows up."""
    if receiver.get("managed_by_config"):
        return _skip("receiver_reachable", "the receiver is managed by the config file")
    reply = await api.request("POST", "/api/receiver/scan", json={"ip": receiver.get("ip")})
    if reply.status == 200:
        return _pass("receiver_reachable", f"the director sees the receiver at {receiver.get('ip')}")
    return _fail("receiver_reachable", f"the director cannot find the receiver at {receiver.get('ip')}",
                 REACH_FIX, EXIT_UNREACHABLE)


async def _state(api: DirectorApi) -> tuple[str | None, ApiResponse]:
    reply = await api.request("GET", "/api/status")
    return (str(reply.body.get("state")) if _ok_object(reply) else None), reply


async def _stream(api: DirectorApi, deps: Deps, play: bool, paired: bool) -> Check:
    state, reply = await _state(api)
    if state is None:
        return _unexpected("stream", "/api/status", reply)
    if state == "playing":
        return _pass("stream", "the director is playing")
    if not play:
        return _skip("stream", "nothing is playing; `setup doctor --play` tries it")
    if not paired:
        return _skip("stream", "no receiver is paired")
    return await _play(api, deps)


async def _play(api: DirectorApi, deps: Deps) -> Check:
    reply = await api.request("POST", "/play-now", json={"source_id": None, "duration_min": PLAY_MINUTES})
    if reply.status != 200:
        code = reply.body.get("error") if isinstance(reply.body, dict) else None
        if code in PLAY_REFUSALS:
            return _fail("stream", *PLAY_REFUSALS[code])
        return _unexpected("stream", "/play-now", reply)
    deadline = deps.clock.monotonic() + PLAY_TIMEOUT_S
    while True:
        state, status = await _state(api)
        if state is None:
            return _unexpected("stream", "/api/status", status)
        if state == "playing":
            return _pass("stream", "the director is playing; check the picture on the receiver")
        if state == "halted" or deps.clock.monotonic() >= deadline:
            return _fail("stream", f"playback did not start (director state: {state})", PLAY_FIX, EXIT_UNREACHABLE)
        await deps.clock.sleep(POLL_S)


async def _director_checks(cfg: Config, deps: Deps, play: bool) -> list[Check]:
    api = DirectorApi(cfg, deps.http)
    director = await _guard("director", lambda: _director(api))
    if director.status != "pass":
        return [director, *(_skip(check_id, "the director is not answering")
                            for check_id in ("receiver_paired", "receiver_reachable", "stream"))]
    receiver: dict[str, Any] | None = None

    async def paired_check() -> Check:
        nonlocal receiver
        check, receiver = await _receiver(api)
        return check

    paired = await _guard("receiver_paired", paired_check)
    reachable = (_skip("receiver_reachable", "no paired receiver to look for") if receiver is None
                 else await _guard("receiver_reachable", lambda: _reachable(api, receiver)))
    stream = await _guard("stream", lambda: _stream(api, deps, play, receiver is not None))
    return [director, paired, reachable, stream]


async def _checks(args: argparse.Namespace, deps: Deps) -> list[Check]:
    config, cfg = _config(args.config)
    if cfg is None:
        rest = ("runtime", "ha", "director", "receiver_paired", "receiver_reachable", "stream")
        return [config, *(_skip(check_id, "the config is not valid") for check_id in rest)]
    return [config, _runtime(cfg, deps), await _guard("ha", lambda: _ha(cfg, deps)),
            *await _director_checks(cfg, deps, args.play)]


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    checks = await _checks(args, deps)
    data = {"checks": [check.payload() for check in checks]}
    failed = [check for check in checks if check.status == "fail"]
    if not failed:
        return Result.success(data)
    exit_code = EXIT_USER if any(check.exit_code == EXIT_USER for check in failed) else EXIT_UNREACHABLE
    return Result.failure(exit_code, "checks_failed", f"failed: {', '.join(check.id for check in failed)}",
                          "; ".join(f"{check.id}: {check.fix}" for check in failed), data)
