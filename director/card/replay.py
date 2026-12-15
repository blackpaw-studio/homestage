"""Card replay: a saved card as it looked at a past instant, from Home Assistant's recorded history.

Nothing here touches live state, rules or playback. Each referenced entity takes the last record
at or before the instant (none means missing, so the field hides as it does live), relative times
read the instant as "now", and the image slot shows a stand-in because the image entity has no history.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo

from PIL import Image

from director.card.history import HistoryCache, changes, state_at
from director.card.replay_paint import photo_placeholder, replay_tag
from director.card.service import CardKit
from director.clock import Clock
from director.evaluator import Moment, card_moments
from director.ha import EntityData, HaUnavailable, HistoryRecord
from director.rules import Card, CardSource, HaStateTrigger

MAX_AGE = timedelta(days=30)
MAX_CHANGES_SPAN = timedelta(hours=24)
DISCONNECTED_MESSAGE = "Home Assistant isn't connected, so its history can't be read."
MAX_RAW_LENGTH = 64  # an ISO instant with an offset is under 40 characters
PLACEHOLDER_PX = 256  # drawn once at this size; the renderer scales it to the slot
Home = tuple[float, float]


class ReplayBoundsError(ValueError):
    """A replay time or range outside what can be replayed; `code` is the API's error code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class NotACard(LookupError):
    """The source exists but is a stream: only cards replay."""


def ceil_ms(moment: datetime) -> datetime:
    """`moment` rounded up to the next whole millisecond (unchanged if it already is one).

    HA records carry microseconds but a browser's Date keeps milliseconds: an instant sent back
    truncated would land before the change it names and show the previous state."""
    micro = moment.microsecond
    rounded = -(-micro // 1000) * 1000
    return moment.replace(microsecond=0) + timedelta(microseconds=rounded) if rounded != micro else moment


def _parse_past(raw: str, now: datetime) -> datetime:
    if len(raw) > MAX_RAW_LENGTH:
        raise ReplayBoundsError("at_invalid")
    try:
        moment = datetime.fromisoformat(raw.strip())
    except ValueError:
        raise ReplayBoundsError("at_invalid") from None
    if moment.tzinfo is None:
        raise ReplayBoundsError("at_invalid")
    return moment.astimezone(timezone.utc)


def validate_at(raw: str, now: datetime) -> datetime:
    """`raw` as a UTC instant in [now − 30 days, now). Raises ReplayBoundsError."""
    moment = _parse_past(raw, now)
    if moment >= now:
        raise ReplayBoundsError("at_future")
    if moment < now - MAX_AGE:
        raise ReplayBoundsError("at_too_old")
    return moment


def validate_range(raw_start: str, raw_end: str, now: datetime) -> tuple[datetime, datetime]:
    """A changes range: `start` in the replayable past, `end` after it, at most 24 h long.
    An `end` in the future is clamped to `now`, so a client clock a little ahead still works."""
    start = validate_at(raw_start, now)
    end = min(_parse_past(raw_end, now), now)
    if end < start:
        raise ReplayBoundsError("range_reversed")
    if end - start > MAX_CHANGES_SPAN:
        raise ReplayBoundsError("range_too_long")
    return start, end


@dataclass(frozen=True)
class HistoryHaView:
    """An HaView reading recorded states as of `at`; `home` is HA's current configured location."""

    records: Mapping[str, Sequence[HistoryRecord]]
    at: datetime
    home: Home | None
    connected: bool = True

    def entity(self, entity_id: str) -> EntityData | None:
        record = state_at(self.records.get(entity_id, ()), self.at)
        return None if record is None else EntityData(record.state, record.attributes)


@dataclass(frozen=True)
class Moments:
    moments: tuple[Moment, ...]
    retention_start: datetime | None


def referenced_entities(card: Card) -> tuple[str, ...]:
    """The entities a frame reads: fields and the map tracker (the image entity has no history)."""
    ids = [f.entity_id for f in card.fields]
    if card.map is not None:
        ids.append(card.map.tracker_entity)
    return tuple(dict.fromkeys(ids))


class CardReplay:
    def __init__(self, kit: CardKit, cache: HistoryCache, clock: Clock, tz: Callable[[], tzinfo]) -> None:
        self.kit, self.cache, self.clock, self.tz = kit, cache, clock, tz

    def validate_at(self, raw: str) -> datetime:
        return validate_at(raw, self.clock.now())

    def validate_range(self, raw_start: str, raw_end: str) -> tuple[datetime, datetime]:
        return validate_range(raw_start, raw_end, self.clock.now())

    def _source(self, source_id: str) -> CardSource:
        source = self.kit.settings().source(source_id)
        if source is None:
            raise LookupError(f"no source {source_id!r}")
        if not isinstance(source, CardSource):
            raise NotACard(source_id)
        if not self.kit.ha.connected:
            raise HaUnavailable(DISCONNECTED_MESSAGE)
        return source

    async def moments(self, source_id: str) -> Moments:
        """When the card's ha_state rules would have shown it in the last 30 days, newest first."""
        self._source(source_id)
        rules = [r for r in self.kit.settings().rules
                 if r.source_id == source_id and isinstance(r.trigger, HaStateTrigger)]
        if not rules:
            return Moments((), None)
        now = self.clock.now()
        start = now - MAX_AGE
        ids = sorted({r.trigger.entity_id for r in rules})
        records = await self.cache.trigger_states(ids, start, now)
        found = card_moments(rules, source_id, records, now, self.tz())
        firsts = [series[0].at for series in records.values() if series]
        return Moments(found, max(min(firsts), start) if firsts else None)

    async def changes(self, source_id: str, start: datetime, end: datetime) -> tuple[datetime, ...]:
        """Instants in [start, end] at which any entity the frame reads changed."""
        source = self._source(source_id)
        records = await self.cache.records(referenced_entities(source.card), start, end)
        return changes(records, start, end)

    async def frame(self, source_id: str, at: datetime) -> Image.Image:
        """The card as of `at` (already validated), tagged as a replay."""
        source = self._source(source_id)
        records = await self.cache.records(referenced_entities(source.card), at, at)
        view = HistoryHaView(records, at, self.kit.ha.home)
        picture = photo_placeholder(PLACEHOLDER_PX) if source.card.image_entity is not None else None
        image = await self.kit.preview(source_id, view=view, now=at, picture=picture, skip_picture_fetch=True)
        return await self.kit.run_preview(replay_tag, image, at, self.tz())
