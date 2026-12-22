"""`setup init`: write the director config and create `.env` with empty placeholders."""

from __future__ import annotations

import argparse

from director.setup_cli.deps import Deps
from director.setup_cli.parser import add_command
from director.setup_cli.result import Result

NAME = "init"


def register(subparsers) -> None:
    parser = add_command(subparsers, NAME, "write director.yaml and .env")
    parser.add_argument("--target", required=True, choices=("docker", "macos"))
    parser.add_argument("--bind-ip", required=True, help="this host's LAN address, for the API and HLS")
    parser.add_argument("--lat", required=True, type=float)
    parser.add_argument("--lon", required=True, type=float)
    parser.add_argument("--tz", required=True, help="IANA time zone, e.g. Europe/London")
    parser.add_argument("--ha-url", help="Home Assistant's base URL")
    parser.add_argument("--state-path")
    parser.add_argument("--hls-dir")
    parser.add_argument("--force", action="store_true", help="replace a different config, keeping a backup")


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    return Result.not_implemented(NAME)
