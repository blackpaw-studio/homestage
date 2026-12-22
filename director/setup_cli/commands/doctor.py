"""`setup doctor`: check the whole install and say how to fix what fails."""

from __future__ import annotations

import argparse

from director.setup_cli.deps import Deps
from director.setup_cli.parser import add_command
from director.setup_cli.result import Result

NAME = "doctor"


def register(subparsers) -> None:
    parser = add_command(subparsers, NAME, "check the whole install")
    parser.add_argument("--play", action="store_true", help="play for one minute if nothing is playing")


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    return Result.not_implemented(NAME)
