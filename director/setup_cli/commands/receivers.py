"""`setup receivers scan`: find HomeViews and Apple TVs without the director."""

from __future__ import annotations

import argparse

from director.api_receiver import BadRequest, found_json, private_ipv4
from director.receiver_pyatv import Found
from director.setup_cli.deps import Deps
from director.setup_cli.parser import add_command, add_group
from director.setup_cli.result import EXIT_UNREACHABLE, Result, UnreachableError, UserError

NAME = "receivers"
_STEP = "`receivers scan`"


def register(subparsers) -> None:
    group = add_group(subparsers, NAME, "AirPlay receivers")
    scan = add_command(group, "scan", "list HomeViews and Apple TVs")
    scan.add_argument("--ip", help="ask this one address instead of mDNS")


async def _find(deps: Deps, ip: str | None) -> list[Found]:
    try:
        if ip is None:
            return list(await deps.receivers.discover())
        found = await deps.receivers.scan_ip(ip)
    except OSError as exc:
        raise UnreachableError("scan_failed", f"the network scan failed: {type(exc).__name__}",
                               "check this machine's network connection and firewall (on macOS, allow Local "
                               f"Network access), then run {_STEP} again") from None
    return [] if found is None else [found]


def _none_found(ip: str | None) -> Result:
    if ip is None:
        message = "no AirPlay receiver answered"
        fix = ("check the HomeView is powered on and on this network, then run `receivers scan --ip <its address>` "
               "(the Home app or your router shows the address)")
    else:
        message = f"no AirPlay receiver answered at {ip}"
        fix = "check the address and that the HomeView is powered on, then run `receivers scan --ip` again"
    return Result.failure(EXIT_UNREACHABLE, "no_receivers", message, fix, data={"receivers": []})


def _multicast_blocked(deps: Deps) -> Result | None:
    try:
        deps.multicast_probe()
    except OSError as exc:
        where = ("allow this terminal app under System Settings > Privacy & Security > Local Network"
                 if deps.platform == "darwin" else "check this computer's firewall and network connection")
        return Result.failure(EXIT_UNREACHABLE, "multicast_blocked",
                              f"this computer could not send the discovery request ({type(exc).__name__})",
                              f"{where}, then run {_STEP} again; or run `receivers scan --ip <address>` with the "
                              "HomeView's address", data={"receivers": []})
    return None


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    if args.ip is not None:
        try:
            private_ipv4(args.ip)
        except BadRequest:
            raise UserError("bad_ip", "--ip must be a private IPv4 address",
                            "use the HomeView's LAN address, e.g. 192.168.1.50") from None
    found = await _find(deps, args.ip)
    if not found:
        blocked = _multicast_blocked(deps) if args.ip is None else None
        return blocked or _none_found(args.ip)
    ordered = sorted(found, key=lambda f: (not f.homeview, f.name.lower(), f.ip))
    return Result.success({"receivers": [found_json(f) for f in ordered]})
