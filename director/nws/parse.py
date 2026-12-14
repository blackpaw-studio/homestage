"""An api.weather.gov alerts reply reduced to the normalized alert list the `nws.alerts` entity carries."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from director.activities.model import SEVERITY_ORDER

POINT_DECIMALS = 4
MAX_TEXT_CHARS = 120  # event and headline are drawn and logged; a body can hold far more than any header shows


class NwsParseError(Exception):
    """The body is not an NWS alert collection."""


def point(lat: float, lon: float) -> str:
    """`lat,lon` the way api.weather.gov names a point: 4 decimals, no trailing zeros. A longer or padded form
    is answered with a redirect, and redirects are not followed."""
    return f"{_coordinate(lat)},{_coordinate(lon)}"


def _coordinate(value: float) -> str:
    text = f"{round(value, POINT_DECIMALS):.{POINT_DECIMALS}f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _text(value: object, limit: int | None = None) -> str | None:
    return value[:limit] if isinstance(value, str) and value else None


def _normalized(props: Mapping[str, Any]) -> dict | None:
    """One alert; None when it is not a live, real alert (a cancellation, a test) or lacks an id or event."""
    if props.get("status") != "Actual" or props.get("messageType") == "Cancel":
        return None
    alert_id, event = _text(props.get("id")), _text(props.get("event"), MAX_TEXT_CHARS)
    if alert_id is None or event is None:
        return None
    severity = props.get("severity")
    return {"id": alert_id, "event": event,
            "severity": severity if severity in SEVERITY_ORDER else "Unknown",
            "headline": _text(props.get("headline"), MAX_TEXT_CHARS), "onset": _text(props.get("onset")),
            "ends": _text(props.get("ends")) or _text(props.get("expires")), "sent": _text(props.get("sent"))}


def parse_alerts(body: bytes) -> tuple[dict, ...]:
    """The alerts in a reply, in the order given. Raises NwsParseError when the body is not a feature collection."""
    try:
        doc = json.loads(body)
    except (ValueError, RecursionError):
        raise NwsParseError("the reply is not JSON") from None
    features = doc.get("features") if isinstance(doc, Mapping) else None
    if not isinstance(features, list) or not all(isinstance(f, Mapping) for f in features):
        raise NwsParseError("the reply has no feature list")
    found = (_normalized(f["properties"]) for f in features if isinstance(f.get("properties"), Mapping))
    return tuple(a for a in found if a is not None)
