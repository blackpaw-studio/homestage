"""The live feed of an event card."""

from __future__ import annotations

from director.card.event.model import EventKit, EventSpec
from director.card.render_pool import RenderPool
from director.clock import Clock


class EventFeed:
    def __init__(self, source_id: str, spec: EventSpec, kit: EventKit, clock: Clock, pool: RenderPool) -> None:
        raise NotImplementedError

    async def start(self) -> None:
        raise NotImplementedError

    async def stop(self) -> None:
        raise NotImplementedError

    def frame_bytes(self) -> bytes:
        raise NotImplementedError
