"""`setup ha check`: connect to Home Assistant with the configured token."""

from __future__ import annotations

import argparse

from director.setup_cli.deps import Deps
from director.setup_cli.parser import add_command, add_group
from director.setup_cli.result import Result

NAME = "ha"


def register(subparsers) -> None:
    group = add_group(subparsers, NAME, "Home Assistant")
    add_command(group, "check", "check the connection and token")


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    return Result.not_implemented(f"{NAME}.{args.action}")
