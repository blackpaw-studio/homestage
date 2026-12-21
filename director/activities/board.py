"""The activity board: what the header reads. The live activities list, Home Assistant's state, and a signal for
either changing.

One board serves every feed. Its list comes from a provider (the current settings), so an edit reaches running
feeds without a restart: `edited()` is called after a save, and wakes everything listening.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import datetime
from typing import Protocol

from director.activities.model import Activity
from director.ha import EntityData
from director.activities.select import EntityView, Inactive, ReasonLog, Selected, select

Remove = Callable[[], None]


class ListenableHa(EntityView, Protocol):
    def add_listener(self, listener: Callable[[], None]) -> Remove: ...


class ActivityBoard:
    def __init__(self, activities: Callable[[], tuple[Activity, ...]], ha: ListenableHa,
                 reasons: ReasonLog | None = None) -> None:
        self._activities = activities
        self._ha = ha
        self._reasons = ReasonLog() if reasons is None else reasons
        self._listeners: list[Callable[[], None]] = []

    def select(self, now: datetime, drawable: Collection[str]) -> Selected | Inactive:
        """The activity to show now, among those whose template is in `drawable`. Why others can't show is
        logged once per change."""
        usable = tuple(a for a in self._activities() if a.template.type in drawable)
        result = select(usable, self._ha, now)
        self._reasons.observe(result)
        return result

    def watched(self, template_type: str) -> tuple[tuple[Activity, EntityData | None], ...]:
        """Every enabled activity of `template_type` with its entity as it is now, shown or not: what the header
        reads to know when one of them next appears."""
        return tuple((a, self._ha.entity(a.entity)) for a in self._activities()
                     if a.enabled and a.template.type == template_type)

    def order(self) -> tuple[str, ...]:
        """Every activity's id, in list order (what decides the compact's next candidate)."""
        return tuple(a.id for a in self._activities())

    def add_listener(self, listener: Callable[[], None]) -> Remove:
        """Call `listener` whenever HA's state changes or the activities list is edited."""
        self._listeners.append(listener)
        remove_ha = self._ha.add_listener(listener)

        def remove() -> None:
            remove_ha()
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def edited(self) -> None:
        """The activities list was saved: tell every listener to look again."""
        for listener in list(self._listeners):
            listener()
