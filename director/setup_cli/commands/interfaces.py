"""`setup interfaces`: this host's LAN addresses, to choose `--bind-ip` from."""

from __future__ import annotations

import argparse

from director.setup_cli.deps import Deps
from director.setup_cli.parser import add_command
from director.setup_cli.result import Result

NAME = "interfaces"


def register(subparsers) -> None:
    add_command(subparsers, NAME, "list this host's LAN addresses")


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    return Result.not_implemented(NAME)
