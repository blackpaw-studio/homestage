"""`setup init`: write the director config and create `.env` with empty placeholders.

The config is validated before anything is written. An existing, different config is replaced only with
--force, after a backup. `.env` only ever gains missing keys.
"""

from __future__ import annotations

import argparse
import itertools
import os
from pathlib import Path

import yaml

from director.atomic import atomic_write, atomic_write_bytes, default_writer, read_bytes
from director.config import HA_TOKEN_ENV, ConfigError, parse_config
from director.setup_cli.deps import Deps
from director.setup_cli.env_file import add_missing_keys
from director.setup_cli.parser import add_command
from director.setup_cli.result import Result, UserError

NAME = "init"
# The container runs as another user and reads the config through a bind mount; it holds no secrets.
CONFIG_MODE = 0o644
_HEADER = "# Written by `director setup init`. Every option: config/director.example.yaml.\n"


def register(subparsers) -> None:
    parser = add_command(subparsers, NAME, "write director.yaml and .env")
    parser.add_argument("--target", required=True, choices=("docker", "macos"))
    parser.add_argument("--bind-ip", required=True, help="this host's LAN address, for the API and HLS")
    parser.add_argument("--lat", required=True, type=float)
    parser.add_argument("--lon", required=True, type=float)
    parser.add_argument("--tz", required=True, help="IANA time zone, e.g. Europe/London")
    parser.add_argument("--ha-url", help="Home Assistant's base URL")
    parser.add_argument("--state-path")
    parser.add_argument("--hls-dir")
    parser.add_argument("--force", action="store_true", help="replace a different config, keeping a backup")


def _render(args: argparse.Namespace, repo_root: Path) -> str:
    in_docker = args.target == "docker"
    state_path = args.state_path or (
        "/data/state.json" if in_docker else str(repo_root / "data" / "state.json"))
    hls_dir = args.hls_dir or ("/hls" if in_docker else str(repo_root / "hls"))
    ha = {} if args.ha_url is None else {"ha": {"url": args.ha_url, "token_env": HA_TOKEN_ENV}}
    config = {
        "api": {"bind_ip": args.bind_ip, "port": 8780},
        "hls": {"bind_ip": args.bind_ip, "port": 8765, "out_dir": hls_dir},
        "location": {"lat": args.lat, "lon": args.lon, "tz": args.tz},
        "state_path": state_path,
        **ha,
    }
    return _HEADER + yaml.safe_dump(config, sort_keys=False)


def _write_config_file(path: Path, text: str) -> None:
    def writer(fh, content: str) -> None:
        default_writer(fh, content)
        os.fchmod(fh.fileno(), CONFIG_MODE)

    atomic_write(path, text, writer=writer)


def _backup(path: Path, content: bytes, deps: Deps) -> Path:
    """Copy `content` beside `path`, owner-only (an old config may hold a camera password)."""
    stem = f"{path.name}.bak-{deps.clock.now():%Y%m%d-%H%M%S}"
    names = itertools.chain([stem], (f"{stem}-{n}" for n in itertools.count(1)))
    target = next(candidate for name in names if not (candidate := path.with_name(name)).exists())
    atomic_write_bytes(target, content)
    return target


def _write_config(path: Path, text: str, force: bool, deps: Deps) -> tuple[bool, Path | None]:
    """(changed, backup). A different existing file is refused without `force`."""
    existing = read_bytes(path)
    if existing == text.encode():
        return False, None
    if existing is not None and not force:
        raise UserError("config_exists", f"{path} already exists and differs",
                        "keep it, or run init again with --force to replace it (a backup is made)")
    backup = None if existing is None else _backup(path, existing, deps)
    _write_config_file(path.resolve(), text)
    return True, backup


def _same_file(first: str, second: str) -> bool:
    """True when both names reach one file: one path once links are followed, or one inode."""
    if os.path.realpath(first) == os.path.realpath(second):
        return True
    try:
        return os.path.samefile(first, second)
    except OSError:  # one of them does not exist yet
        return False


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    if _same_file(args.config, args.env_file):
        raise UserError("same_file", "--config and --env-file are the same file",
                        "give the config and the env file two different paths, then run init again")
    if args.bind_ip not in {address.ip for address in deps.host_addresses()}:
        raise UserError("bad_bind_ip", "--bind-ip is not a LAN address of this host",
                        "pick an address from `director setup interfaces`")
    text = _render(args, deps.repo_root)
    try:
        parse_config(text, args.config)
    except ConfigError as exc:
        raise UserError("invalid_value", str(exc), "correct the value the message names and run init again") from None
    try:
        changed, backup = _write_config(Path(args.config), text, args.force, deps)
        added = add_missing_keys(args.env_file, (HA_TOKEN_ENV,))
    except OSError as exc:
        raise UserError("cannot_write", f"cannot write {exc.filename or args.config}: {exc.strerror}",
                        "make the path a writable file (remove it if it is a directory) and run init again") from None
    return Result.success({
        "changed": changed or bool(added),
        "config": args.config,
        "env_file": args.env_file,
        "added_env_keys": list(added),
        "backup": None if backup is None else str(backup),
    })
