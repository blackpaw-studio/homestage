"""Which source answers for an entity id: an exact virtual id (`weather.rain`) or a virtual domain (`nws`) goes to its
own source, everything else to Home Assistant. A virtual domain is reserved, so an unknown id in it is unavailable and
never asked of HA. A virtual source is keyed by an entity id or by a domain; the exact id wins."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Protocol

from director.activities.board import ListenableHa, Remove
from director.ha import EntityData


class _HaView(ListenableHa, Protocol):
    @property
    def connected(self) -> bool: ...

    @property
    def home(self) -> tuple[float, float] | None: ...


class EntityRouter:
    def __init__(self, ha: ListenableHa, virtual: Mapping[str, ListenableHa]) -> None:
        self._ha = ha
        self._virtual = dict(virtual)

    def entity(self, entity_id: str) -> EntityData | None:
        source = self._virtual.get(entity_id) or self._virtual.get(entity_id.partition(".")[0], self._ha)
        return source.entity(entity_id)

    def add_listener(self, listener: Callable[[], None]) -> Remove:
        """Call `listener` when any source changes. Returns a function that detaches it from all of them."""
        removers = [source.add_listener(listener) for source in (self._ha, *self._virtual.values())]

        def remove() -> None:
            for detach in removers:
                detach()

        return remove


class RoutedHa(EntityRouter):
    """The router as a whole HA view for the card feeds and renderer: the same entity routing, plus HA's link state
    and home. A card that reads a virtual entity (the agenda card's `agenda.today`) sees it, and re-renders when it
    changes."""

    def __init__(self, ha: "_HaView", virtual: Mapping[str, ListenableHa]) -> None:
        super().__init__(ha, virtual)
        self._link = ha

    @property
    def connected(self) -> bool:
        return self._link.connected

    @property
    def home(self) -> tuple[float, float] | None:
        return self._link.home
