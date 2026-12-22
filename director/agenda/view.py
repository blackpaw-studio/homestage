"""HA's states with the director's own virtual entities laid over them.

The runner decides rules from one snapshot of `states()`. Virtual entities (`agenda.today`) never reach Home
Assistant, so without this overlay a rule that reads one would never match.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from director.ha import EntityData


class _Entities(Protocol):
    def entity(self, entity_id: str) -> EntityData | None: ...


class _States(_Entities, Protocol):
    @property
    def connected(self) -> bool: ...

    @property
    def status(self) -> str: ...

    def states(self) -> Mapping[str, str]: ...


class WithVirtualStates:
    def __init__(self, ha: _States, virtual: Mapping[str, _Entities]) -> None:
        self._ha = ha
        self._virtual = dict(virtual)

    @property
    def connected(self) -> bool:
        return self._ha.connected

    @property
    def status(self) -> str:
        return self._ha.status

    def calendar_errors(self) -> Mapping[str, str]:
        """What the virtual entities couldn't load. While HA is down its own calendars are left out (that is reported
        on its own); links and CalDAV calendars still show."""
        connected = self._ha.connected
        return {key: message for source in self._virtual.values()
                for key, message in getattr(source, "errors", dict)().items()
                if connected or not key.startswith("calendar.")}

    def states(self) -> Mapping[str, str]:
        overlay = {entity_id: data.state for entity_id, source in self._virtual.items()
                   if (data := source.entity(entity_id)) is not None}
        return {**self._ha.states(), **overlay}

    def entity(self, entity_id: str) -> EntityData | None:
        source = self._virtual.get(entity_id)
        return self._ha.entity(entity_id) if source is None else source.entity(entity_id)
