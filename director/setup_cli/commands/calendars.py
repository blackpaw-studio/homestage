"""`setup calendars list|set`: choose the Home Assistant calendars to show."""

from __future__ import annotations

import argparse

from director.setup_cli.deps import Deps
from director.setup_cli.parser import add_command, add_group
from director.setup_cli.result import Result

NAME = "calendars"


def register(subparsers) -> None:
    group = add_group(subparsers, NAME, "Home Assistant calendars")
    add_command(group, "list", "list Home Assistant's calendars")
    choose = add_command(group, "set", "show these calendars (the director must be running)")
    choose.add_argument("entities", nargs="+", metavar="entity", help="e.g. calendar.family")


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    return Result.not_implemented(f"{NAME}.{args.action}")
