"""`setup service install|uninstall`: keep the director running on macOS with a LaunchAgent."""

from __future__ import annotations

import argparse

from director.setup_cli.deps import Deps
from director.setup_cli.parser import add_command, add_group
from director.setup_cli.result import Result

NAME = "service"


def register(subparsers) -> None:
    group = add_group(subparsers, NAME, "the macOS LaunchAgent")
    add_command(group, "install", "start the director now and at login")
    add_command(group, "uninstall", "stop and remove it, keeping config and data")


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    return Result.not_implemented(f"{NAME}.{args.action}")
