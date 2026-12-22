"""`setup interfaces`: this host's LAN addresses, to choose `--bind-ip` from."""

from __future__ import annotations

import argparse
from dataclasses import asdict

from director.setup_cli.deps import Deps
from director.setup_cli.parser import add_command
from director.setup_cli.result import Result, UserError

NAME = "interfaces"


def register(subparsers) -> None:
    add_command(subparsers, NAME, "list this host's LAN addresses")


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    addresses = deps.host_addresses()
    if not addresses:
        raise UserError("no_lan_address", "this host has no private IPv4 address",
                        "connect this machine to the same network as the HomeView, then run the step again")
    return Result.success({"interfaces": [asdict(address) for address in addresses]})
