"""Which source answers for an entity id: a virtual domain (`nws`) goes to its own source, everything else to Home
Assistant. A virtual domain is reserved, so an unknown id in it is unavailable and never asked of HA."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from director.activities.board import ListenableHa, Remove
from director.ha import EntityData


class EntityRouter:
    def __init__(self, ha: ListenableHa, virtual: Mapping[str, ListenableHa]) -> None:
        self._ha = ha
        self._virtual = dict(virtual)

    def entity(self, entity_id: str) -> EntityData | None:
        source = self._virtual.get(entity_id.partition(".")[0], self._ha)
        return source.entity(entity_id)

    def add_listener(self, listener: Callable[[], None]) -> Remove:
        """Call `listener` when any source changes. Returns a function that detaches it from all of them."""
        removers = [source.add_listener(listener) for source in (self._ha, *self._virtual.values())]

        def remove() -> None:
            for detach in removers:
                detach()

        return remove
