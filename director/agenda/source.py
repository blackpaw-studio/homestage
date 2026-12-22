"""The seam every calendar kind (Home Assistant, ICS link, CalDAV) implements.

The agenda poller holds one ``CalendarSource`` per calendar, keeps its last good events and error,
and merges them into today's agenda. A source reports failure only by raising ``CalendarFailed``
with a short fixed reason: never a URL, a credential or a response body.
"""

from __future__ import annotations

from collections.abc import Hashable
from datetime import datetime, tzinfo
from typing import Protocol

from director.agenda.events import Event

# Reasons native sources may report; Home Assistant sources keep HA's own wording.
NATIVE_REASONS = frozenset({
    "auth failed", "not found", "unreachable", "timed out", "too large",
    "not a calendar", "address not allowed", "redirected to another server",
})


class CalendarFailed(Exception):
    """A calendar could not be read. ``reason`` is safe to show to the user and to log. With ``drop``, the
    calendar's last good events are no longer true and are removed rather than kept."""

    def __init__(self, reason: str, *, drop: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.drop = drop


class CalendarSource(Protocol):
    id: str
    poll_s: float
    stale_s: float
    native: bool  # added in HomeStage (a link or CalDAV), not read through Home Assistant

    async def fetch(self, start: datetime, end: datetime, tz: tzinfo) -> tuple[Event, ...]:
        """Events overlapping [start, end) in ``tz``; raises ``CalendarFailed``."""
        ...

    def signature(self) -> Hashable:
        """Changes when the source should be refetched right away."""
        ...
