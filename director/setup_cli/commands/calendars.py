"""`setup calendars list|set`: choose the Home Assistant calendars to show."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from director.config import load_config
from director.setup_cli.commands.ha import probe_home
from director.setup_cli.deps import Deps
from director.setup_cli.director_api import ApiResponse, DirectorApi
from director.setup_cli.parser import add_command, add_group
from director.setup_cli.result import Result, UnreachableError, UserError

NAME = "calendars"
SETTINGS_PATH = "/api/settings"
# All a PUT must carry. The director keeps every field left out, including ones this version doesn't know.
REQUIRED_FIELDS = ("enabled", "retry_count", "sources", "rules")
SAVE_ATTEMPTS = 2  # the second only when someone else saved between our GET and PUT


def register(subparsers) -> None:
    group = add_group(subparsers, NAME, "Home Assistant calendars")
    add_command(group, "list", "list Home Assistant's calendars")
    choose = add_command(group, "set", "show these calendars (the director must be running)")
    choose.add_argument("entities", nargs="+", metavar="entity", help="e.g. calendar.family")


def _unexpected(reply: ApiResponse) -> UnreachableError:
    return UnreachableError(
        "unexpected_director_reply", f"the director answered {reply.status} to {SETTINGS_PATH}",
        "check that the director is up to date and its log for errors, then run this step again")


def _refusal(reply: ApiResponse) -> UserError | UnreachableError:
    """What a PUT that neither saved nor was stale means."""
    body = reply.body if isinstance(reply.body, dict) else {}
    if reply.status == 422 and isinstance(body.get("fields"), dict):
        named = "; ".join(f"{field}: {why}" for field, why in body["fields"].items())
        return UserError("settings_rejected", f"the director refused the settings: {named}",
                         "correct what the message names (here or in the web UI), then run this step again")
    if reply.status == 423:
        return UserError("settings_unreadable", "the director cannot read its settings file, so it will not save",
                         "check the director's log, repair or move the settings file, restart the director")
    if body.get("error") == "save_failed":
        return UserError("save_failed", "the director could not write its settings file",
                         "check free space and permissions where the director keeps its state, then retry")
    return _unexpected(reply)


async def _save(api: DirectorApi, chosen: list[str]) -> bool:
    """Make `chosen` the saved calendars; False when they already are."""
    for _ in range(SAVE_ATTEMPTS):
        reply = await api.request("GET", SETTINGS_PATH)
        if reply.status != 200:
            raise _unexpected(reply)
        current: dict[str, Any] = reply.body["settings"]
        if current.get("calendars", []) == chosen:
            return False
        settings = {**{name: current[name] for name in REQUIRED_FIELDS}, "calendars": chosen}
        saved = await api.request("PUT", SETTINGS_PATH, json={
            "settings_version": reply.body["settings_version"], "settings": settings})
        if saved.status == 200:
            return True
        if not (saved.status == 409 and isinstance(saved.body, dict) and saved.body.get("error") == "stale"):
            raise _refusal(saved)
    raise UserError("settings_changed", "the settings kept changing while saving",
                    "finish editing in the web UI, then run this step again")


async def _set(args: argparse.Namespace, deps: Deps, entities: Sequence[str]) -> Result:
    cfg = load_config(args.config)
    known = {calendar.entity_id for calendar in (await probe_home(cfg, deps)).calendars}
    chosen = list(dict.fromkeys(entities))
    missing = [entity for entity in chosen if entity not in known]
    if missing:
        raise UserError("unknown_calendar", f"Home Assistant has no {', '.join(missing)}",
                        "run `python -m director setup calendars list` and use entity ids from it")
    changed = await _save(DirectorApi(cfg, deps.http), chosen)
    return Result.success({"calendars": chosen, "changed": changed})


async def run(args: argparse.Namespace, deps: Deps) -> Result:
    if args.action == "set":
        return await _set(args, deps, args.entities)
    report = await probe_home(load_config(args.config), deps)
    return Result.success({"calendars": [asdict(calendar) for calendar in report.calendars]})
