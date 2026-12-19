"""When a trigger's `expires` ends it: the live timestamp plus the configured minutes.

The timestamp is parsed by the same `instant` the delivery card uses for its ETA, so the card's
"now" and the rule's end agree on what counts as a moment.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from director.card.format import instant
from director.ha import EntityData
from director.rules import HaStateTrigger


def expiry_instant(trigger: object, entity_of: Callable[[str], EntityData | None]) -> datetime | None:
    """The absolute end `T + after_min` (UTC), or None when the trigger has no `expires` or T is missing,
    unavailable or unparseable (the rule then behaves as if it had none)."""
    if not isinstance(trigger, HaStateTrigger) or trigger.expires is None:
        return None
    expires = trigger.expires
    moment = instant(entity_of(expires.entity), expires.attribute)
    if moment is None:
        return None
    return moment.astimezone(timezone.utc) + timedelta(minutes=expires.after_min)
