"""`setup pair start|finish`: pair a receiver through the running director.

The director holds the pairing session, so the two runs share only its id, kept owner-only in
`<state dir>/setup-session.json`. `finish` picks the video address before it sends the PIN, so a
missing one costs no PIN. Once the PIN is accepted, any failure cancels the session: the next step
is always a fresh `pair start`. The same goes for a `finish` stopped (Ctrl-C, SIGTERM) from the moment
the PIN is sent.
"""

from __future__ import annotations

import argparse
import contextlib
import json
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

from director.api_receiver import PIN_RE
from director.atomic import atomic_write, private_writer
from director.config import load_config
from director.receiver_setup import SESSION_TTL_S
from director.setup_cli.deps import Deps
from director.setup_cli.director_api import DirectorApi
from director.setup_cli.parser import add_command, add_group
from director.setup_cli.result import EXIT_USER, Result, SetupError, UnreachableError, UserError

NAME = "pair"
SESSION_FILE = "setup-session.json"
_API = "/api/receiver"
# The session is already gone or is someone else's: cancelling now could end another pairing.
_NOT_OURS = frozenset({"no_session", "expired", "busy", "managed_by_config"})

# The director's error codes (`api_receiver.STATUS_FOR`) -> how `setup` exits, what happened, what to do.
# `{again}` is the `pair start` command to rerun.
_PROBLEMS: Mapping[str, tuple[type[SetupError], str, str]] = {
    "managed_by_config": (UserError, "the director config sets the receiver",
                          "nothing to pair: remove `device:` from the director config and restart to pair here"),
    "busy": (UserError, "another pairing is open on the director",
             "finish or cancel it in the web UI, or wait for it to expire (up to 10 minutes), then {again}"),
    "no_session": (UserError, "the director has no such pairing session", "{again}"),
    "expired": (UserError, "the pairing session expired", "be at the HomeView, then {again}"),
    "not_paired": (UserError, "the session has no accepted PIN", "{again}"),
    "not_tested": (UserError, "the test card has not played", "{again}"),
    "receiver_busy": (UserError, "the receiver is playing something else",
                      "stop what is playing on the receiver, then {again}"),
    "bad_pin": (UserError, "the PIN must be 4 digits", "pass the 4 digits on the receiver's screen as --pin"),
    "pin_mismatch": (UserError, "the receiver did not accept that PIN", "{again} for a new PIN"),
    "bad_ip": (UserError, "not a private IPv4 address", "pass the receiver's LAN address as --ip"),
    "bad_address": (UserError, "the director cannot serve video from that address",
                    "pass one of this host's LAN addresses as --bind-ip (see `setup interfaces`)"),
    "bad_name": (UserError, "the receiver refused the pairing name", "{again}"),
    "not_found": (UserError, "the director did not find that receiver",
                  "run `setup receivers scan` and use an id from it, adding --ip if mDNS does not find it"),
    "unreachable": (UnreachableError, "the director cannot reach the receiver",
                    "check the receiver is powered on and on this network, then {again}"),
    "refused": (UserError, "the receiver refused to pair",
                "allow access in the Home app (Speakers & TV: Everyone on the Same Network), then {again}"),
    "test_failed": (UnreachableError, "the test card did not play",
                    "check the receiver can reach this host (firewall, --bind-ip), then {again}"),
    "save_failed": (UserError, "the director could not save the receiver",
                    "check its data directory is writable and has space, then {again}"),
}


def register(subparsers) -> None:
    group = add_group(subparsers, NAME, "pair a receiver (the director must be running)")
    start = add_command(group, "start", "show a PIN on the receiver")
    start.add_argument("--receiver", required=True, help="an id from `receivers scan`")
    start.add_argument("--ip", help="the receiver's address, when mDNS does not find it")
    finish = add_command(group, "finish", "enter the PIN, show a test card and save")
    finish.add_argument("--pin", required=True, help="the PIN the receiver shows")
    finish.add_argument("--bind-ip", help="the address the receiver fetches video from")


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    cfg = load_config(args.config)
    api = DirectorApi(cfg, deps.http)
    session_file = Path(cfg.state_path).parent / SESSION_FILE
    if args.action == "start":
        return await _start(api, session_file, args.receiver, args.ip)
    return await _finish(api, session_file, args.pin, args.bind_ip, deps)


# ---- the session file ------------------------------------------------------------------


def _load(path: Path) -> dict[str, Any] | None:
    try:
        saved = json.loads(path.read_text())
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return None
    except OSError as exc:
        raise _unsaved(path, exc) from None
    valid = isinstance(saved, dict) and all(isinstance(saved.get(k), str) for k in ("session_id", "receiver"))
    return saved if valid else None


def _unsaved(path: Path, exc: OSError) -> UserError:
    return UserError("session_not_saved", f"cannot use {path} ({type(exc).__name__})",
                     f"run `setup` as the director's user, with {path.parent} writable")


def _delete(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass  # a stale id is harmless: the director rejects it


# ---- talking to the director -----------------------------------------------------------


def _again(receiver: str, ip: str | None) -> str:
    address = f" --ip {ip}" if ip else ""
    return f"run `setup pair start --receiver {receiver}{address}` again"


def _problem(code: str, again: str) -> SetupError:
    if code not in _PROBLEMS:
        return UnreachableError("unexpected_director_reply", f"the director answered {code!r}",
                                "check the director's log and that it runs the same version as `setup`")
    kind, message, fix = _PROBLEMS[code]
    return kind(code, message, fix.format(again=again))


async def _call(api: DirectorApi, method: str, path: str, again: str, **body: Any) -> Any:
    response = await api.request(method, _API + path, json=body or None)
    if response.status == 200:
        return response.body
    error = response.body.get("error") if isinstance(response.body, dict) else None
    raise _problem(str(error or f"HTTP {response.status}"), again)


async def _cancel(api: DirectorApi) -> None:
    """Best effort: an unreachable director expires the session by itself."""
    try:
        await api.request("POST", f"{_API}/pair/cancel")
    except SetupError:
        pass


# ---- start -----------------------------------------------------------------------------


async def _find(api: DirectorApi, receiver: str, ip: str | None, again: str) -> dict[str, Any]:
    """The director only pairs with what it has found itself."""
    if ip:
        found = [(await _call(api, "POST", "/scan", again, ip=ip))["receiver"]]
    else:
        found = (await _call(api, "POST", "/discover", again))["receivers"]
    match = next((f for f in found if f["id"] == receiver), None)
    if match is None:
        raise _problem("not_found", again)
    return match


async def _start(api: DirectorApi, session_file: Path, receiver: str, ip: str | None) -> Result:
    again = _again(receiver, ip)
    found = await _find(api, receiver, ip, again)
    saved = _load(session_file)
    reuse = {} if saved is None else {"session_id": saved["session_id"]}
    started = await _call(api, "POST", "/pair/start", again, receiver=receiver, **reuse)
    record = {"session_id": started["session_id"], "receiver": receiver, "ip": ip}
    try:
        atomic_write(session_file, json.dumps(record), private_writer())
    except OSError as exc:
        await _cancel(api)
        raise _unsaved(session_file, exc) from None
    return Result.success({"receiver": found, "expires_in_s": SESSION_TTL_S})


# ---- finish ----------------------------------------------------------------------------


async def _address(api: DirectorApi, wanted: str | None, again: str) -> str | Result:
    """The flag, else the config's fixed address, else the one on the receiver's subnet."""
    network = await _call(api, "GET", "/interfaces", again)
    fixed = network["fixed"]
    choices = [fixed] if fixed else [a["ip"] for a in network["addresses"]]
    chosen = wanted or fixed or network["recommended"]
    if chosen in choices:
        return chosen
    listed = ", ".join(choices) or "none"
    code, message = (("bad_address", "this host does not serve video from that --bind-ip") if wanted
                     else ("no_address", "no address of this host is on the receiver's network"))
    return Result.failure(EXIT_USER, code, message, f"run `setup pair finish` again with --bind-ip, one of: {listed}",
                          data={"addresses": network["addresses"]})


async def _finish(api: DirectorApi, session_file: Path, pin: str, bind_ip: str | None, deps: Deps) -> Result:
    saved = _load(session_file)
    if saved is None:
        raise UserError("no_session", "no pairing was started",
                        "run `setup pair start --receiver <id>` first (ids: `setup receivers scan`)")
    again = _again(saved["receiver"], saved.get("ip"))
    if not PIN_RE.fullmatch(pin):
        raise _problem("bad_pin", again)
    address = await _address(api, bind_ip, again)
    if isinstance(address, Result):
        return address
    session_id = saved["session_id"]
    async with _abandoned_if_cut_short(api, session_file):
        try:
            await _call(api, "POST", "/pair/finish", again, session_id=session_id, pin=pin)
        except SetupError as exc:
            if exc.code in ("no_session", "expired"):
                _delete(session_file)
            raise
        return await _test_and_commit(api, session_file, session_id, address, again, deps)


async def _test_and_commit(api: DirectorApi, session_file: Path, session_id: str, bind_ip: str, again: str,
                           deps: Deps) -> Result:
    """Play the test card for as long as the director says, then save; else leave no session."""
    try:
        card = await _call(api, "POST", "/test", again, session_id=session_id, bind_ip=bind_ip)
        await deps.clock.sleep(card["seconds"])
        receiver = await _call(api, "POST", "/commit", again, session_id=session_id)
    except UnreachableError as exc:
        await _abandon(api, session_file, exc.code)
        fix = exc.fix if again in exc.fix else f"{exc.fix}; then {again}"
        raise UnreachableError(exc.code, exc.message, fix) from None
    except SetupError as exc:
        await _abandon(api, session_file, exc.code)
        raise
    _delete(session_file)
    return Result.success({"changed": True, "receiver": receiver, "test_card_s": card["seconds"],
                           "confirm": f"ask the user whether the test card appeared; if not, {again}"})


@contextlib.asynccontextmanager
async def _abandoned_if_cut_short(api: DirectorApi, session_file: Path) -> AsyncIterator[None]:
    """Cancel the pairing when the run is interrupted or breaks. A `SetupError` is an answer, not a break:
    whoever raised or handled it has decided what becomes of the session."""
    try:
        yield
    except SetupError:
        raise
    except BaseException:
        await _abandon(api, session_file, "")
        raise


async def _abandon(api: DirectorApi, session_file: Path, code: str) -> None:
    try:
        if code not in _NOT_OURS:
            await _cancel(api)
    finally:  # even when the cancel request is itself interrupted
        _delete(session_file)
