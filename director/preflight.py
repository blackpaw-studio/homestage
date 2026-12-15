"""Startup checks for what fails at runtime but that the config schema cannot see: the paths the
director writes to and the addresses it binds. Pure over its inputs; `prepare_dirs` is the one writer."""

from __future__ import annotations

import ipaddress
import os
from collections.abc import Iterable
from pathlib import Path

from director.config import Config

BIND_IP_HINT = "run `ipconfig getifaddr en0` (macOS) or `hostname -I` (Linux) to see this host's address"


def _nearest_existing(path: Path) -> Path:
    """The deepest ancestor that exists. One we can't look inside (no permission to traverse its
    parent) counts as the parent, which is then reported as not writable."""
    for candidate in (path, *path.parents):
        try:
            if candidate.exists():
                return candidate
        except OSError:
            return candidate.parent
    return path


def _writable_dir(directory: Path) -> str | None:
    """Why `directory` can't be written to or created, or None when it can. Creates nothing."""
    anchor = _nearest_existing(directory)
    if not anchor.is_dir():
        return f"{anchor} is not a directory"
    if not os.access(anchor, os.W_OK | os.X_OK):
        return f"{anchor} is not writable"
    return None


def _path_error(key: str, directory: Path, source_run_hint: str) -> list[str]:
    reason = _writable_dir(directory)
    if reason is None:
        return []
    return [f"{key}: cannot use {directory} ({reason}); use {source_run_hint} for a source run, "
            "or make that directory writable"]


def _bind_error(key: str, bind_ip: str | None, host_ips: list[str]) -> list[str]:
    if bind_ip is None:
        return []
    address = ipaddress.ip_address(bind_ip)
    if address.is_loopback or address.version != 4 or bind_ip in host_ips:
        return []
    have = ", ".join(host_ips) or "none found"
    return [f"{key}: {bind_ip} is not an address of this host (this host's private addresses: {have}); "
            f"set it to one of them: {BIND_IP_HINT}"]


def check_runtime(cfg: Config, host_ips: Iterable[str]) -> list[str]:
    """Every reason this config cannot run on this host, one message per problem, naming the key."""
    ips = list(host_ips)
    return [
        *_path_error("state_path", Path(cfg.state_path).parent, "./data"),
        *_path_error("hls.out_dir", Path(cfg.hls.out_dir), "./hls"),
        *_bind_error("hls.bind_ip", cfg.hls.bind_ip, ips),
        *_bind_error("api.bind_ip", cfg.api.bind_ip, ips),
    ]


def prepare_dirs(cfg: Config) -> None:
    """Create the state directory and the HLS output directory (after `check_runtime` passed)."""
    Path(cfg.state_path).parent.mkdir(parents=True, exist_ok=True)
    Path(cfg.hls.out_dir).mkdir(parents=True, exist_ok=True)
