"""What drives a New Year feed: the clock, the entity, the home's zone and the delay, read at each look.

Nothing read here can end the show. A read that fails is reported and stood in for: no word from the entity, and the
last zone and delay that did work. So on doubt the card runs by the clock.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from datetime import timedelta, timezone, tzinfo

from director.card.event.model import EventKit, EventSpec
from director.card.event.new_year.timeline import State, step, year_for
from director.card.event.still import build_new_year
from director.clock import Clock
from director.rules import MAX_PLAYBACK_DELAY_S

_LOGGER = logging.getLogger(__name__)


class NewYearShow:
    """Loop-only. `cue` is the moment after which no shell is fired."""

    def __init__(self, source_id: str, spec: EventSpec, kit: EventKit, clock: Clock, delay: Callable[[], float],
                 report: Callable[[str, Exception], None]) -> None:
        self._source_id = source_id
        self._entity_id = spec.entity
        self._kit = kit
        self._clock = clock
        self._read_delay = delay
        self._report = report
        self._delay = spec.playback_delay_s
        self._zone: tzinfo = timezone.utc
        self._state: State = None
        self._heard: str | None = None
        self.cue = math.inf

    def setup(self) -> tuple[Callable, int, int]:
        """What draws the scene, and with what; the work is done off the loop."""
        self._refresh()
        seen = self._clock.now() + timedelta(seconds=self._delay)
        return build_new_year, year_for(seen.astimezone(self._zone)), self._kit.size

    def headed(self, inner):
        return inner  # no header: nothing is laid over the fireworks

    def begin(self, mono: float) -> float:
        return self._step(None)

    def touch(self, mono: float) -> None:
        """Nothing to keep: a feed that starts again finds its place by the clock."""

    def advance(self, mono: float, t: float) -> float:
        return self._step(t)

    def tasks(self) -> tuple:
        return ()

    def _step(self, t: float | None) -> float:
        self._refresh()
        entity = self._entity()
        self._state, t, self.cue = step(self._state, self._clock.now(), self._delay, self._zone, entity, t)
        if entity != self._heard:  # what was heard, and when in the show, for reading the log afterwards
            self._heard = entity
            _LOGGER.info("new year card: source=%s entity=%s t=%.1f", self._source_id, entity, t)
        return t

    def _refresh(self) -> None:
        try:
            self._zone = self._kit.zone()
        except Exception as exc:
            self._report("time zone", exc)
        try:
            delay = self._read_delay()
            if 0 <= delay <= MAX_PLAYBACK_DELAY_S:
                self._delay = delay
        except Exception as exc:
            self._report("delay", exc)

    def _entity(self) -> str | None:
        if self._entity_id is None:
            return None
        try:
            return self._kit.state(self._entity_id)
        except Exception as exc:
            self._report("entity", exc)
            return None
