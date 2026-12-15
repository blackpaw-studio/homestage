"""The recorded ESPN responses (tests/fixtures/sports/README.md) and the derived live cases built from them."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "sports"


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def raw(name: str) -> bytes:
    return (FIXTURES / f"{name}.json").read_bytes()


def body(doc: dict) -> bytes:
    return json.dumps(doc).encode()


def event_ids(doc: dict) -> list[str]:
    return [e["id"] for e in doc["events"]]


def derive(doc: dict, event_id: str, *, state: str, period: int = 0, short_detail: str | None = None,
           display_clock: str = "0:00", start: datetime | None = None,
           scores: tuple[str, str] | None = None) -> dict:
    """A copy of `doc` whose event `event_id` has the given status (and optionally start time and scores, home first
    as ESPN lists them). The state name ESPN uses for it is derived from `state`."""
    out = deepcopy(doc)
    names = {"pre": "STATUS_SCHEDULED", "in": "STATUS_IN_PROGRESS", "post": "STATUS_FINAL"}
    event = next(e for e in out["events"] if e["id"] == event_id)
    detail = short_detail or {"pre": "12/15 - 7:30 PM EST", "in": "5:00 - 2nd", "post": "Final"}[state]
    status = {"clock": 0.0, "displayClock": display_clock, "period": period,
              "type": {"id": "0", "name": names[state], "state": state, "completed": state == "post",
                       "description": detail, "detail": detail, "shortDetail": detail}}
    event["status"] = status
    competition = event["competitions"][0]
    competition["status"] = deepcopy(status)
    if start is not None:
        stamp = start.strftime("%Y-%m-%dT%H:%MZ")
        event["date"] = competition["date"] = competition["startDate"] = stamp
    if scores is not None:
        for competitor, score in zip(competition["competitors"], scores):
            competitor["score"] = score
    return out
