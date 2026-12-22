"""`setup pair start|finish`: pair a receiver through the running director."""

from __future__ import annotations

import argparse

from director.setup_cli.deps import Deps
from director.setup_cli.parser import add_command, add_group
from director.setup_cli.result import Result

NAME = "pair"


def register(subparsers) -> None:
    group = add_group(subparsers, NAME, "pair a receiver (the director must be running)")
    start = add_command(group, "start", "show a PIN on the receiver")
    start.add_argument("--receiver", required=True, help="an id from `receivers scan`")
    start.add_argument("--ip", help="the receiver's address, when mDNS does not find it")
    finish = add_command(group, "finish", "enter the PIN, show a test card and save")
    finish.add_argument("--pin", required=True, help="the PIN the receiver shows")
    finish.add_argument("--bind-ip", help="the address the receiver fetches video from")


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    return Result.not_implemented(f"{NAME}.{args.action}")
