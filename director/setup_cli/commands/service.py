"""`setup service install|uninstall`: keep the director running on macOS with a LaunchAgent.

The agent holds paths only: the director reads its secrets from `--env-file`.
"""

from __future__ import annotations

import argparse
import os
import plistlib
import shutil
from dataclasses import dataclass
from pathlib import Path

from director.atomic import atomic_write_bytes
from director.config import load_config
from director.preflight import check_runtime
from director.setup_cli.deps import Deps, ProcessResult
from director.setup_cli.parser import add_command, add_group
from director.setup_cli.result import Result, UnreachableError, UserError

NAME = "service"

TEMPLATE = "scripts/macos/studio.blackpaw.homestage.plist"
# Homebrew's directories: an agent's shell (over SSH, say) may not have them on PATH, and launchd never does.
FFMPEG_FALLBACK_DIRS: tuple[str, ...] = ("/opt/homebrew/bin", "/usr/local/bin")
SYSTEM_PATH = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
LOG_DIR = "Library/Logs/HomeStage"
# `bootout` returns before the director has exited; launchd kills it after 20 s.
UNLOAD_WAIT_S = 25.0
POLL_S = 0.5
BOOTSTRAP_ATTEMPTS = 3


@dataclass(frozen=True)
class Install:
    """What the preflight found: every path absolute."""

    python: Path
    config: Path
    env_file: Path
    web_root: Path
    ffmpeg_dir: str
    url: str


def register(subparsers) -> None:
    group = add_group(subparsers, NAME, "the macOS LaunchAgent")
    add_command(group, "install", "start the director now and at login")
    add_command(group, "uninstall", "stop and remove it, keeping config and data")


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    if deps.platform != "darwin":
        raise UserError("not_macos", "the service step is for macOS only",
                        "on Linux run the director with Docker Compose: `docker compose up -d`")
    home = deps.environ.get("HOME")
    if not home:
        raise UserError("no_home", "HOME is not set", "run the step from your own user's shell")
    if args.action == "install":
        return await _install(args, deps, Path(home))
    return await _uninstall(deps, Path(home))


def _ffmpeg_dir(deps: Deps) -> str | None:
    for directories in (deps.environ.get("PATH", ""), os.pathsep.join(FFMPEG_FALLBACK_DIRS)):
        found = shutil.which("ffmpeg", path=directories) if directories else None
        if found:
            return str(Path(found).absolute().parent)
    return None


def _preflight(args: argparse.Namespace, deps: Deps) -> Install:
    root = deps.repo_root.absolute()
    python = root / ".venv/bin/python"  # not resolved: the venv is found through this very path
    if not os.access(python, os.X_OK):
        raise UserError("no_venv", f"{python} does not exist", f"run `./setup.sh` in {root}")
    web_root = root / "web/dist"
    if not (web_root / "index.html").is_file():
        raise UserError("no_web_build", f"the web UI is not built in {web_root}",
                        f"run `npm ci && npm run build` in {root / 'web'}")
    ffmpeg_dir = _ffmpeg_dir(deps)
    if ffmpeg_dir is None:
        raise UserError("no_ffmpeg", "ffmpeg was not found", "install it with `brew install ffmpeg`")
    config = Path(args.config).absolute()
    cfg = load_config(config)
    problems = check_runtime(cfg, [address.ip for address in deps.host_addresses()])
    if problems:
        raise UserError("invalid_config", "; ".join(problems), f"correct {config} and run the step again")
    env_file = Path(args.env_file).absolute()
    if not env_file.is_file():  # the director refuses to start without the file it is told to read
        raise UserError("no_env_file", f"{env_file} does not exist", "run `python -m director setup init` first")
    return Install(python, config, env_file, web_root, ffmpeg_dir, f"http://{cfg.api.bind_ip}:{cfg.api.port}")


def _render(found: Install, root: Path, logs: Path) -> bytes:
    agent = plistlib.loads((root / TEMPLATE).read_bytes())
    log = str(logs / "director.log")
    return plistlib.dumps({
        **agent,
        "ProgramArguments": [str(found.python), "-m", "director", "--config", str(found.config),
                             "--env-file", str(found.env_file), "--web-root", str(found.web_root)],
        "WorkingDirectory": str(root),
        "EnvironmentVariables": {"PATH": os.pathsep.join(dict.fromkeys((found.ffmpeg_dir, *SYSTEM_PATH)))},
        "StandardOutPath": log,
        "StandardErrorPath": log,
    })


def _agent_path(home: Path, label: str) -> Path:
    return home / "Library/LaunchAgents" / f"{label}.plist"


def _label(deps: Deps) -> str:
    return plistlib.loads((deps.repo_root / TEMPLATE).read_bytes())["Label"]


async def _launchctl(deps: Deps, *args: str) -> ProcessResult:
    try:
        return await deps.run_process(("launchctl", *args))
    except TimeoutError:
        raise UnreachableError("launchctl_timeout", f"`launchctl {args[0]}` did not answer",
                               "run the step again; if it repeats, log out and back in") from None


def _launchctl_failed(verb: str, result: ProcessResult, fix: str) -> UserError:
    reason = result.stderr.strip() or f"exit {result.returncode}"
    return UserError("launchctl_failed", f"`launchctl {verb}` failed: {reason}", fix)


async def _loaded(deps: Deps, target: str) -> bool:
    return (await _launchctl(deps, "print", target)).returncode == 0


async def _bootout(deps: Deps, target: str) -> None:
    """Stop the agent and wait until launchd has let go of it."""
    result = await _launchctl(deps, "bootout", target)
    deadline = deps.clock.monotonic() + UNLOAD_WAIT_S
    while await _loaded(deps, target):
        if deps.clock.monotonic() >= deadline:
            raise _launchctl_failed("bootout", result, "run the step again from the logged-in user's Terminal")
        await deps.clock.sleep(POLL_S)


async def _bootstrap(deps: Deps, domain: str, path: Path, log: Path) -> None:
    for attempt in range(1, BOOTSTRAP_ATTEMPTS + 1):
        result = await _launchctl(deps, "bootstrap", domain, str(path))
        if result.returncode == 0:
            return
        if attempt < BOOTSTRAP_ATTEMPTS:
            await deps.clock.sleep(POLL_S)
    raise _launchctl_failed("bootstrap", result,
                            f"run the step again from the logged-in user's Terminal; see {log}")


async def _install(args: argparse.Namespace, deps: Deps, home: Path) -> Result:
    found = _preflight(args, deps)
    domain = f"gui/{os.getuid()}"
    if (await _launchctl(deps, "print", domain)).returncode != 0:
        raise UserError("no_gui_session", "this user has no desktop session for a LaunchAgent to run in",
                        "log in to the Mac's desktop as this user (not only over SSH), then run the step again")
    root, logs, label = deps.repo_root.absolute(), home / LOG_DIR, _label(deps)
    path, target = _agent_path(home, label), f"{domain}/{label}"
    agent = _render(found, root, logs)
    written = path.read_bytes() if path.is_file() else None
    restarted = await _loaded(deps, target)

    logs.mkdir(parents=True, exist_ok=True)
    if agent != written:
        atomic_write_bytes(path, agent)
    if restarted:  # always: the config or .env may have changed since it started
        await _bootout(deps, target)
    await _launchctl(deps, "enable", target)  # a label once disabled would refuse to bootstrap
    log = logs / "director.log"
    await _bootstrap(deps, domain, path, log)
    return Result.success({"changed": agent != written or not restarted, "restarted": restarted,
                           "plist": str(path), "log": str(log), "url": found.url})


async def _uninstall(deps: Deps, home: Path) -> Result:
    label = _label(deps)
    path, target = _agent_path(home, label), f"gui/{os.getuid()}/{label}"
    loaded, present = await _loaded(deps, target), path.is_file()
    if loaded:
        await _bootout(deps, target)
    path.unlink(missing_ok=True)
    return Result.success({"changed": loaded or present, "plist": str(path)})
