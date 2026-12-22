"""`setup ha check`: connect to Home Assistant with the configured token."""

from __future__ import annotations

import argparse

from director.config import Config, load_config
from director.setup_cli.deps import Deps
from director.setup_cli.ha_probe import HaReport, probe
from director.setup_cli.parser import add_command, add_group
from director.setup_cli.result import Result, UserError

NAME = "ha"


def register(subparsers) -> None:
    group = add_group(subparsers, NAME, "Home Assistant")
    add_command(group, "check", "check the connection and token")


async def probe_home(cfg: Config, deps: Deps) -> HaReport:
    """Probe the configured Home Assistant with its token from `deps.environ`."""
    if cfg.ha is None:
        raise UserError(
            "ha_not_configured", "the director config has no Home Assistant",
            "run `python -m director setup init` again with --ha-url and your other values plus --force, "
            "then run this step again")
    return await probe(cfg.ha, deps.environ.get(cfg.ha.token_env), deps.ws_connect)


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    report = await probe_home(load_config(args.config), deps)
    return Result.success({"version": report.version, "auth": "ok", "calendar_count": len(report.calendars)})
