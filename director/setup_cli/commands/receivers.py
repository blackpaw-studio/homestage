"""`setup receivers scan`: find HomeViews and Apple TVs without the director."""

from __future__ import annotations

import argparse

from director.setup_cli.deps import Deps
from director.setup_cli.parser import add_command, add_group
from director.setup_cli.result import Result

NAME = "receivers"


def register(subparsers) -> None:
    group = add_group(subparsers, NAME, "AirPlay receivers")
    scan = add_command(group, "scan", "list HomeViews and Apple TVs")
    scan.add_argument("--ip", help="ask this one address instead of mDNS")


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    return Result.not_implemented(f"{NAME}.{args.action}")
