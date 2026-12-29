"""The rules evaluator: what should be playing now, and when that can next change. Pure.

`desired(now, inputs)` walks Play now and then the rules in order and returns the
first enabled, matching, unsuppressed rule whose source exists. `next_wake` is the
earliest future instant at which `desired` could change without an outside event
(a window or active-hours edge, a hold or cap, a suppression, skip or manual expiry).
HA state changes, Now Playing changes and settings saves wake the runner on their own.

HA and Now Playing triggers share one path (`HeldTrigger`): each is tracked while it matches
and held for `hold_after_min` after it stops, capped by `max_min`, with the same re-arm rule.

All instants are compared in UTC: comparing two datetimes that share a tzinfo
ignores DST folds.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Literal

from director.activities.model import AGENDA_TODAY
from director.ha import EntityData, HistoryRecord
from director.now_playing_state import NpState
from director.rules import (
    DAYS,
    INSTANT_EVENTS,
    ActiveHours,
    HaEventTrigger,
    HaStateTrigger,
    HeldTrigger,
    NowPlayingTrigger,
    Rule,
    ScheduleTrigger,
    SportsTrigger,
    SunTrigger,
    WeatherTrigger,
    parse_hhmm,
)
from director.settings import MANUAL_RULE_ID, EffectiveSettings
from director.sun import Sun

MANUAL = MANUAL_RULE_ID
HELD = (HaStateTrigger, NowPlayingTrigger, WeatherTrigger, SportsTrigger)  # isinstance form of HeldTrigger
UNTIMED = (*HELD, HaEventTrigger)  # triggers with no calendar window: they wait on a sensor
_SEARCH_DAYS = 9  # a weekly schedule's next window is at most 8 days out


@dataclass(frozen=True)
class Window:
    """A [start, end) interval in UTC."""

    start: datetime
    end: datetime

    def contains(self, moment: datetime) -> bool:
        return self.start <= moment < self.end


@dataclass(frozen=True)
class RotationInfo:
    """Where a rotating show stands: 1-based `index` of `count` rotate rules, the rule next in line
    and when this slot ends. Status only; it is not part of the key."""

    index: int
    count: int
    next_rule_id: str
    slot_end: datetime


@dataclass(frozen=True)
class Desired:
    """What should play. `until` is None while an HA rule matches with no cap or active-hours end.

    `start` is always the rule's activation start (dismissal matches on it). While rotating,
    `slot_start` is when this rule's slot began, so every slot is its own activation.
    """

    rule_id: str
    source_id: str
    start: datetime
    until: datetime | None
    slot_start: datetime | None = None
    rotation: RotationInfo | None = None

    @property
    def key(self) -> tuple:
        """Identity of the activation: a new key means stop and start; same key only extends."""
        base = (self.rule_id, self.start, self.source_id)
        return base if self.slot_start is None else (*base, self.slot_start)


@dataclass(frozen=True)
class Manual:
    """Play now: above every rule until `until`; not persisted."""

    source_id: str
    start: datetime
    until: datetime


@dataclass(frozen=True)
class Suppression:
    """A dismissed activation; it ends at `expires_at`, fixed when the dismissal happened."""

    rule_id: str
    activation_start: datetime
    expires_at: datetime


@dataclass(frozen=True)
class Track:
    """A held trigger's current activation: when it began and when it stopped matching
    (None while it matches). Past its cap a matching track is kept, inactive, until a non-match
    drops it: that is the re-arm rule.

    `expires_at` is the live ETA-based end (re-read each step; None when the trigger has none or its
    timestamp is unreadable). Once it passes after the show began, `expired` latches and `expires_at` freezes:
    the track is kept, inactive, until a non-match drops it, however the ETA moves afterwards.

    A track born with its ETA end already past is `stale` instead: inactive, but it keeps re-reading the ETA
    (the order's status can beat the ETA sensor's update, which still holds the previous order's time) and
    starts, from that step, once the ETA is ahead of `now` or unreadable."""

    start: datetime
    cleared_at: datetime | None = None
    expires_at: datetime | None = None
    expired: bool = False
    stale: bool = False


@dataclass(frozen=True)
class Rotation:
    """The rotation cursor, owned by the runner in memory. `rule_id` is the last rule shown by
    rotation (or playing alone); `slot_start` is set only in phase "slot". "solo" is a lone rotate
    rule playing normally; "paused" is a take-over, Play now or a block holding the screen."""

    rule_id: str
    phase: Literal["slot", "solo", "paused"]
    slot_start: datetime | None = None


@dataclass(frozen=True)
class PopUp:
    """An `ha_event` trigger's open window: `start` is its first fire (it keys the activation, so a re-fire only
    extends what plays) and `last_fire` the latest, which sets the end."""

    start: datetime
    last_fire: datetime


HaHistory = Mapping[HeldTrigger, Track]
PopUps = Mapping[HaEventTrigger, PopUp]
Matches = Callable[[HeldTrigger], bool]


@dataclass(frozen=True)
class Inputs:
    settings: EffectiveSettings
    sun: Sun
    tz: tzinfo
    ha_history: HaHistory = None  # type: ignore[assignment]
    suppressions: tuple[Suppression, ...] = ()
    skip_until: datetime | None = None
    manual: Manual | None = None
    rotation: Rotation | None = None
    popups: PopUps = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.ha_history is None:
            object.__setattr__(self, "ha_history", {})
        if self.popups is None:
            object.__setattr__(self, "popups", {})


@dataclass(frozen=True)
class NextFire:
    """The next rule expected to fire; `at` is None when it waits on a sensor."""

    rule_id: str
    rule_name: str
    at: datetime | None
    window: Window | None


# ---- time helpers -----------------------------------------------------------------------------------


def _utc(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc)


def _local(day: date, clock: time, tz: tzinfo) -> datetime:
    return _utc(datetime.combine(day, clock, tzinfo=tz))


def _local_day(moment: datetime, tz: tzinfo) -> date:
    return moment.astimezone(tz).date()


def next_local_midnight(moment: datetime, tz: tzinfo) -> datetime:
    return _local(_local_day(moment, tz) + timedelta(days=1), time(0), tz)


def _span(day: date, start: str, end: str, tz: tzinfo) -> Window:
    """HH:MM start on `day` to the next HH:MM end (the following day if end <= start)."""
    start_t, end_t = parse_hhmm(start), parse_hhmm(end)
    end_day = day if end_t > start_t else day + timedelta(days=1)
    return Window(_local(day, start_t, tz), _local(end_day, end_t, tz))


# ---- trigger windows --------------------------------------------------------------------------------


def _sun_window(trigger: SunTrigger, day: date, sun: Sun) -> Window | None:
    if trigger.event in INSTANT_EVENTS:
        instant = sun.sunrise(day) if trigger.event == "sunrise" else sun.sunset(day)
        if instant is None:
            return None
        start, end = instant, instant
    else:
        interval = sun.golden_hour(day, rising=trigger.event == "golden_hour_morning")
        if interval is None:
            return None
        start, end = interval
    start = _utc(start + timedelta(minutes=trigger.start_offset_min))
    end = _utc(end + timedelta(minutes=trigger.end_offset_min))
    return Window(start, end) if start < end else None


def trigger_window(trigger: SunTrigger | ScheduleTrigger, day: date, sun: Sun, tz: tzinfo) -> Window | None:
    """The window belonging to local date `day` (a schedule's start weekday), if any."""
    if isinstance(trigger, SunTrigger):
        return _sun_window(trigger, day, sun)
    if DAYS[day.weekday()] not in trigger.days:
        return None
    return _span(day, trigger.start, trigger.end, tz)


def _windows(trigger: SunTrigger | ScheduleTrigger, first: date, count: int, sun: Sun, tz: tzinfo) -> list[Window]:
    days = (first + timedelta(days=n) for n in range(count))
    return [w for w in (trigger_window(trigger, d, sun, tz) for d in days) if w is not None]


def _current_window(trigger: SunTrigger | ScheduleTrigger, now: datetime, sun: Sun, tz: tzinfo) -> Window | None:
    first = _local_day(now, tz) - timedelta(days=1)
    return next((w for w in _windows(trigger, first, 3, sun, tz) if w.contains(now)), None)


def _upcoming_windows(trigger: SunTrigger | ScheduleTrigger, now: datetime, sun: Sun, tz: tzinfo) -> list[Window]:
    """Windows that haven't ended by `now`, in start order."""
    first = _local_day(now, tz) - timedelta(days=1)
    return sorted((w for w in _windows(trigger, first, _SEARCH_DAYS, sun, tz) if w.end > now),
                  key=lambda w: w.start)


# ---- active hours -------------------------------------------------------------------------------------


def _ah_spans(ah: ActiveHours, now: datetime, tz: tzinfo, days: int = 3) -> list[Window]:
    first = _local_day(now, tz) - timedelta(days=1)
    return [_span(first + timedelta(days=n), ah.start, ah.end, tz) for n in range(days)]


def _ah_span_at(ah: ActiveHours, now: datetime, tz: tzinfo) -> Window | None:
    return next((s for s in _ah_spans(ah, now, tz) if s.contains(now)), None)


def in_active_hours(ah: ActiveHours | None, now: datetime, tz: tzinfo) -> bool:
    return ah is None or _ah_span_at(ah, now, tz) is not None


def _ah_edges_after(ah: ActiveHours, now: datetime, tz: tzinfo) -> list[datetime]:
    return [edge for s in _ah_spans(ah, now, tz) for edge in (s.start, s.end) if edge > now]


def _first_active(ah: ActiveHours | None, window: Window, tz: tzinfo) -> datetime | None:
    """Earliest instant of `window` inside the active hours."""
    if ah is None:
        return window.start
    if _ah_span_at(ah, window.start, tz) is not None:
        return window.start
    starts = [s.start for s in _ah_spans(ah, window.start, tz) if s.start > window.start]
    first = min(starts, default=None)
    return first if first is not None and first < window.end else None


# ---- Home Assistant tracking --------------------------------------------------------------------------


def _fresh(now: datetime, expires_at: datetime | None) -> Track:
    """A new activation; stale (inactive, re-reading the ETA) when its ETA end has already passed."""
    return Track(now, expires_at=expires_at, stale=expires_at is not None and now >= expires_at)


def _step(track: Track | None, matching: bool, trigger: HeldTrigger, now: datetime,
          expires_at: datetime | None = None) -> Track | None:
    if track is None:
        return _fresh(now, expires_at) if matching else None
    if track.expired:
        return replace(track, cleared_at=None) if matching else None  # dismissed; a clear re-arms
    if track.stale:
        if not matching:
            return None
        return _fresh(now, expires_at) if expires_at is None or now < expires_at else replace(track, expires_at=expires_at)
    if trigger.max_min is not None and now >= track.start + timedelta(minutes=trigger.max_min):
        return replace(track, cleared_at=None) if matching else None  # capped; a clear re-arms
    if expires_at is not None and now >= expires_at:
        return replace(track, cleared_at=None, expires_at=expires_at, expired=True) if matching else None
    hold = timedelta(minutes=trigger.hold_after_min)
    if track.cleared_at is not None and now >= track.cleared_at + hold:
        return _fresh(now, expires_at) if matching else None
    track = replace(track, expires_at=expires_at)
    if matching:
        return replace(track, cleared_at=None)
    return track if track.cleared_at is not None else replace(track, cleared_at=now)


# A scrub (seeking) or a buffer (loading, also pyatv's mapping of MRP Interrupted) keeps a match:
# the spec's "not matching" states are paused, stopped, idle and disconnected, and with a hold of 0
# a scrub would otherwise stop and restart the stream.
NP_MATCHING_STATES = frozenset({"playing", "seeking", "loading"})


def now_playing_matches(trigger: NowPlayingTrigger, state: NpState | None) -> bool:
    """Connected and playing (or seeking or loading), in one of the trigger's apps (any app when it
    lists none). For an Apple TV the app is the MRP app id (plan N4): one that reports none matches
    only `any app`. An HA player's app is its app id or its app name (an untitled HA player is
    already idle, see ha_media)."""
    if state is None or state.status != "connected" or state.play_state not in NP_MATCHING_STATES:
        return False
    if not trigger.apps or state.app_id in trigger.apps:
        return True
    return trigger.entity_id is not None and state.app_name is not None and state.app_name in trigger.apps


LIVE_GAME = "IN"


def sports_matches(trigger: SportsTrigger, entity: EntityData | None) -> bool:
    """A live game only: no entity (not polled yet, or stale) and PRE, POST and NOT_FOUND all count as not matching,
    so the 30 minute final linger never keeps the rule on."""
    return entity is not None and entity.state == LIVE_GAME


def held_matches(ha_states: Mapping[str, str], ha_connected: bool,
                 now_playing: Mapping[str, NpState],
                 weather: Callable[[WeatherTrigger], bool] = lambda _trigger: False,
                 sports: Callable[[SportsTrigger], bool] = lambda _trigger: False) -> Matches:
    """Whether each held trigger matches, from one snapshot of HA, of the Apple TVs and (through `weather` and
    `sports`) of the built-in weather and score sources. A disconnected HA client or a non-numeric state for a numeric
    match counts as not matching; a weather or sports trigger does not depend on HA at all, and nor does an HA trigger
    on the director's own `agenda.today`."""
    def matches(trigger: HeldTrigger) -> bool:
        if isinstance(trigger, NowPlayingTrigger):
            return now_playing_matches(trigger, now_playing.get(trigger.key))
        if isinstance(trigger, WeatherTrigger):
            return weather(trigger)
        if isinstance(trigger, SportsTrigger):
            return sports(trigger)
        known = ha_connected or trigger.entity_id == AGENDA_TODAY
        return known and trigger.match.matches(ha_states.get(trigger.entity_id))

    return matches


def advance_held(history: HaHistory, rules: Iterable[Rule], matches: Matches, now: datetime,
                 expiry: Callable[[HeldTrigger], datetime | None] = lambda _trigger: None) -> dict[HeldTrigger, Track]:
    """Next history of every held trigger. Keyed by the whole trigger, so editing it resets tracking.
    `expiry` gives a trigger's live ETA-based end (T + after_min), or None when it has none."""
    now = _utc(now)
    triggers = {r.trigger for r in rules if isinstance(r.trigger, HELD)}
    result: dict[HeldTrigger, Track] = {}
    for trigger in triggers:
        track = _step(history.get(trigger), matches(trigger), trigger, now, expiry(trigger))
        if track is not None:
            result[trigger] = track
    return result


def advance_ha(history: HaHistory, rules: Iterable[Rule], states: Mapping[str, str], connected: bool,
               now: datetime) -> dict[HeldTrigger, Track]:
    """`advance_held` with no Apple TV state (Now Playing triggers count as not matching)."""
    return advance_held(history, rules, held_matches(states, connected, {}), now)


def _ha_end(track: Track, trigger: HeldTrigger, with_expiry: bool = True) -> datetime | None:
    """When this activation ends if nothing changes: the cap, the ETA expiry or the hold after a clear."""
    ends = []
    if with_expiry and track.expires_at is not None:
        ends.append(track.expires_at)
    if trigger.max_min is not None:
        ends.append(track.start + timedelta(minutes=trigger.max_min))
    if track.cleared_at is not None:
        ends.append(track.cleared_at + timedelta(minutes=trigger.hold_after_min))
    return min(ends, default=None)


def _ha_activation(trigger: HeldTrigger, now: datetime, history: HaHistory) -> tuple[datetime, datetime | None] | None:
    track = history.get(trigger)
    if track is None:
        return None
    end = _ha_end(track, trigger)
    if end is not None and now >= end:
        return None
    return track.start, end


# ---- pop-ups: fire times ------------------------------------------------------------------------------


def _popup_end(trigger: HaEventTrigger, popup: PopUp) -> datetime:
    return _utc(popup.last_fire) + timedelta(seconds=trigger.show_for_s)


def record_fire(popups: PopUps, rules: Iterable[Rule], entity_id: str, before: EntityData | None,
                after: EntityData, now: datetime) -> dict[HaEventTrigger, PopUp]:
    """The pop-up windows after `entity_id` changed from `before` to `after` at `now`: a fire opens a window
    or, inside an open one, moves its end (its start stays). Only windows of triggers still in `rules` and
    still open are kept."""
    now = _utc(now)
    triggers = {r.trigger for r in rules if isinstance(r.trigger, HaEventTrigger)}
    kept = {t: p for t, p in popups.items() if t in triggers and now < _popup_end(t, p)}
    for trigger in triggers:
        if trigger.entity_id != entity_id or not trigger.fires(before, after):
            continue
        current = kept.get(trigger)
        kept[trigger] = PopUp(now, now) if current is None else replace(current, last_fire=now)
    return kept


def _popup_activation(trigger: HaEventTrigger, now: datetime, popups: PopUps) -> tuple[datetime, datetime] | None:
    popup = popups.get(trigger)
    if popup is None:
        return None
    end = _popup_end(trigger, popup)
    return (_utc(popup.start), end) if now < end else None


# ---- replay: moments from recorded history -------------------------------------------------------------

MOMENT_LIMIT = 50


@dataclass(frozen=True)
class Moment:
    """A past period when a card's rule would have shown it; `end` is None while still in progress."""

    rule_id: str
    rule_name: str
    start: datetime
    end: datetime | None


def ha_moments(trigger: HaStateTrigger, records: Sequence[HistoryRecord], until: datetime
               ) -> tuple[tuple[datetime, datetime | None], ...]:
    """(start, end) of each activation the trigger would have had over recorded states.

    Folds the live `_step` over the records, stepping at each pending hold or cap end before the
    next record, as the runner's wake does. An activation whose end is after `until` has end None.
    """
    until = _utc(until)
    out: list[tuple[datetime, datetime | None]] = []
    track: Track | None = None
    shown = False  # the current track's moment is open (not yet closed at its end)
    matching = False

    def settle(upto: datetime) -> None:
        nonlocal track, shown
        while shown and track is not None:
            end = _ha_end(track, trigger)
            if end is None or end > upto:
                return
            out.append((track.start, end))
            started = track.start
            track = _step(track, matching, trigger, end)
            shown = track is not None and track.start != started

    for record in sorted(records, key=lambda r: r.at):
        moment = _utc(record.at)
        if moment > until:
            break
        settle(moment)
        matching = trigger.match.matches(record.state)
        previous = track
        track = _step(track, matching, trigger, moment)
        if track is not None and (previous is None or track.start != previous.start):
            shown = True
    settle(until)
    if shown and track is not None:
        out.append((track.start, None))
    return tuple(out)


def _clip_to_active_hours(start: datetime, end: datetime | None, ah: ActiveHours, until: datetime,
                          tz: tzinfo) -> list[tuple[datetime, datetime | None]]:
    limit = until if end is None else end
    first = _local_day(start, tz) - timedelta(days=1)
    days = (_local_day(limit, tz) - first).days + 2
    pieces = []
    for n in range(days):
        span = _span(first + timedelta(days=n), ah.start, ah.end, tz)
        piece_start, piece_end = max(start, span.start), min(limit, span.end)
        if piece_start >= piece_end:
            continue
        open_ended = end is None and span.end >= until
        pieces.append((piece_start, None if open_ended else piece_end))
    return pieces


def card_moments(rules: Iterable[Rule], source_id: str, records: Mapping[str, Sequence[HistoryRecord]],
                 until: datetime, tz: tzinfo, limit: int = MOMENT_LIMIT) -> tuple[Moment, ...]:
    """Moments of every ha_state rule showing `source_id` (enabled or not), clipped to the rule's
    active hours, newest first. Priority between rules is ignored."""
    until = _utc(until)
    found: list[Moment] = []
    for rule in rules:
        trigger = rule.trigger
        if rule.source_id != source_id or not isinstance(trigger, HaStateTrigger):
            continue
        for start, end in ha_moments(trigger, records.get(trigger.entity_id, ()), until):
            pieces = ([(start, end)] if rule.active_hours is None
                      else _clip_to_active_hours(start, end, rule.active_hours, until, tz))
            found += [Moment(rule.id, rule.name, a, b) for a, b in pieces]
    found.sort(key=lambda m: m.start, reverse=True)
    return tuple(found[:limit])


# ---- evaluation ---------------------------------------------------------------------------------------


def _activation(rule: Rule, now: datetime, i: Inputs) -> tuple[datetime, datetime | None] | None:
    """(start, until) of the rule's activation at `now`, before suppression."""
    trigger = rule.trigger
    if isinstance(trigger, HaEventTrigger):
        found = _popup_activation(trigger, now, i.popups)
    elif isinstance(trigger, HELD):
        found = _ha_activation(trigger, now, i.ha_history)
    else:
        window = _current_window(trigger, now, i.sun, i.tz)
        found = None if window is None else (window.start, window.end)
    if found is None:
        return None
    start, until = found
    if rule.active_hours is not None:
        span = _ah_span_at(rule.active_hours, now, i.tz)
        if span is None:
            return None
        until = span.end if until is None else min(until, span.end)
    return start, until


def _suppressed(rule_id: str, start: datetime, now: datetime, suppressions: Iterable[Suppression]) -> bool:
    return any(s.rule_id == rule_id and s.activation_start == start and now < s.expires_at for s in suppressions)


def _rules_blocked(now: datetime, i: Inputs) -> bool:
    return not i.settings.enabled or (i.skip_until is not None and now < i.skip_until)


def _manual_live(now: datetime, i: Inputs) -> bool:
    manual = i.manual
    return manual is not None and now < manual.until and i.settings.source(manual.source_id) is not None


Eligible = tuple[Rule, datetime, datetime | None]  # a rule with its (start, until) activation


def _eligible(rule: Rule, now: datetime, i: Inputs) -> tuple[datetime, datetime | None] | None:
    """The rule's activation if it may play now: enabled, has a source, active and not dismissed."""
    if not rule.enabled or i.settings.source(rule.source_id) is None:
        return None
    found = _activation(rule, now, i)
    if found is None or _suppressed(rule.id, found[0], now, i.suppressions):
        return None
    return found


def _eligible_rules(now: datetime, i: Inputs) -> list[Eligible]:
    """Every rule that may play now, in list order; none while the rules are blocked."""
    if _rules_blocked(now, i):
        return []
    return [(rule, *found) for rule in i.settings.rules if (found := _eligible(rule, now, i)) is not None]


def _is_popup(rule: Rule) -> bool:
    return isinstance(rule.trigger, HaEventTrigger)


def _interval(i: Inputs) -> timedelta:
    return timedelta(seconds=i.settings.rotate_interval_s)


def _next_after(rule_id: str, rotating: Sequence[Rule], rules: Sequence[Rule]) -> str:
    """The rotate rule after `rule_id`, wrapping. A rule that dropped out of `rotating` hands over to
    the first rotate rule after its list position; one gone from the settings hands over to the top."""
    ids = [r.id for r in rotating]
    if rule_id in ids:
        return ids[(ids.index(rule_id) + 1) % len(ids)]
    order = [r.id for r in rules]
    if rule_id not in order:
        return ids[0]
    after = order.index(rule_id)
    return next((rid for rid in ids if order.index(rid) > after), ids[0])


def rotation_cursor(now: datetime, i: Inputs) -> Rotation | None:
    """The cursor as of `now`, advanced from `i.rotation`. Idempotent at one instant, so the runner
    stores it and evaluates `desired` at the same `now`."""
    now = _utc(now)
    cur = i.rotation
    eligible = _eligible_rules(now, i)
    rotating = [rule for rule, _, _ in eligible if rule.mode == "rotate" and not _is_popup(rule)]
    holds_screen = _manual_live(now, i) or any(rule.mode == "takeover" or _is_popup(rule) for rule, _, _ in eligible)
    if holds_screen or not rotating:
        return None if cur is None else replace(cur, phase="paused", slot_start=None)
    if len(rotating) == 1:
        return Rotation(rotating[0].id, "solo")
    if cur is None:
        return Rotation(rotating[0].id, "slot", now)
    ids = {r.id for r in rotating}
    following = Rotation(_next_after(cur.rule_id, rotating, i.settings.rules), "slot", now)
    if cur.phase == "paused":
        return following
    if cur.phase == "solo":
        return Rotation(cur.rule_id, "slot", now) if cur.rule_id in ids else following
    if cur.rule_id not in ids or cur.slot_start is None or now >= cur.slot_start + _interval(i):
        return following
    return cur


def _rotated(now: datetime, i: Inputs, eligible: list[Eligible], rotating: list[Rule]) -> Desired:
    cursor = rotation_cursor(now, i)
    assert cursor is not None and cursor.slot_start is not None
    start, until = next((s, u) for rule, s, u in eligible if rule.id == cursor.rule_id)
    rule = next(r for r in rotating if r.id == cursor.rule_id)
    slot_end = cursor.slot_start + _interval(i)
    info = RotationInfo(index=rotating.index(rule) + 1, count=len(rotating),
                        next_rule_id=_next_after(rule.id, rotating, i.settings.rules), slot_end=slot_end)
    return Desired(rule.id, rule.source_id, start, slot_end if until is None else min(until, slot_end),
                   slot_start=cursor.slot_start, rotation=info)


def desired(now: datetime, i: Inputs) -> Desired | None:
    now = _utc(now)
    eligible = _eligible_rules(now, i)
    popup = next(((r, s, u) for r, s, u in eligible if _is_popup(r)), None)  # outranks Play now; mode is moot
    if popup is not None:
        rule, start, until = popup
        return Desired(rule.id, rule.source_id, start, until)
    manual = i.manual
    if manual is not None and _manual_live(now, i):
        return Desired(MANUAL, manual.source_id, _utc(manual.start), _utc(manual.until))
    takeover = next(((r, s, u) for r, s, u in eligible if r.mode == "takeover"), None)
    if takeover is not None:
        rule, start, until = takeover
        return Desired(rule.id, rule.source_id, start, until)
    rotating = [rule for rule, _, _ in eligible]
    if not rotating:
        return None
    if len(rotating) == 1:
        rule, start, until = eligible[0]
        return Desired(rule.id, rule.source_id, start, until)
    return _rotated(now, i, eligible, rotating)


def _rule_edges(rule: Rule, now: datetime, i: Inputs) -> list[datetime]:
    trigger = rule.trigger
    edges: list[datetime] = []
    if isinstance(trigger, HaEventTrigger):
        popup = i.popups.get(trigger)
        if popup is not None:
            edges.append(_popup_end(trigger, popup))
    elif isinstance(trigger, HELD):
        track = i.ha_history.get(trigger)
        end = None if track is None else _ha_end(track, trigger)
        if end is not None:
            edges.append(end)
    else:
        upcoming = _upcoming_windows(trigger, now, i.sun, i.tz)
        edges += [edge for w in upcoming[:2] for edge in (w.start, w.end)]
    if rule.active_hours is not None:
        edges += _ah_edges_after(rule.active_hours, now, i.tz)
    return edges


def next_wake(now: datetime, i: Inputs) -> datetime | None:
    """Earliest instant after `now` at which desired() could change without an outside event."""
    now = _utc(now)
    edges = [s.expires_at for s in i.suppressions]
    if i.skip_until is not None:
        edges.append(i.skip_until)
    if i.manual is not None:
        edges.append(i.manual.until)
    if i.settings.enabled:
        for rule in i.settings.rules:
            if rule.enabled:
                edges += _rule_edges(rule, now, i)
    cursor = rotation_cursor(now, i)
    if cursor is not None and cursor.phase == "slot" and cursor.slot_start is not None:
        edges.append(cursor.slot_start + _interval(i))
    return min((_utc(e) for e in edges if e > now), default=None)


def suppression_for(d: Desired, i: Inputs, now: datetime) -> Suppression | None:
    """The record that dismisses `d`'s activation; None for Play now (it is cleared instead)."""
    rule = i.settings.rule(d.rule_id) if d.rule_id != MANUAL else None
    if rule is None:
        return None
    start = _utc(d.start)
    trigger = rule.trigger
    if isinstance(trigger, HaEventTrigger):
        # Only this window's start is dropped: a re-fire inside it stays dropped, the next window plays.
        return Suppression(rule.id, start, next_local_midnight(_utc(now), i.tz))
    if isinstance(trigger, HELD):
        # Dismissed for the rest of the local day the user dismissed it on, not the day it began. The live ETA end
        # is left out: if the ETA moves later the dismissal must not lapse under a still-running activation.
        ends = [next_local_midnight(_utc(now), i.tz)]
        track = i.ha_history.get(trigger)
        if track is not None and track.start == start and (end := _ha_end(track, trigger, with_expiry=False)) is not None:
            ends.append(end)
        return Suppression(rule.id, start, min(ends))
    windows = _windows(trigger, _local_day(start, i.tz) - timedelta(days=1), 3, i.sun, i.tz)
    window = next((w for w in windows if w.start == start), None)
    expires = window.end if window is not None else next_local_midnight(_utc(now), i.tz)
    return Suppression(rule.id, start, expires)


def rotation_suppressions(d: Desired, i: Inputs, now: datetime) -> tuple[Suppression, ...]:
    """Dismissing a rotating show dismisses the whole rotation: `d`'s rule and every rotate rule eligible
    now, each for its normal span."""
    now = _utc(now)
    shown = [d, *(Desired(rule.id, rule.source_id, start, until)
                  for rule, start, until in _eligible_rules(now, i) if rule.mode == "rotate")]
    first_of_each: dict[str, Desired] = {}
    for x in shown:
        first_of_each.setdefault(x.rule_id, x)  # d wins over its own eligible entry
    records = (suppression_for(x, i, now) for x in first_of_each.values())
    return tuple(r for r in records if r is not None)


def screen_suppressions(d: Desired, i: Inputs, now: datetime) -> tuple[Suppression, ...]:
    """Dismissing everything that could take the screen now: `d`'s activation and every eligible rule's, each for
    its normal span. `d` may be out of date, so its rule can be here twice: that activation and a newer one."""
    now = _utc(now)
    shown = [d, *(Desired(rule.id, rule.source_id, start, until) for rule, start, until in _eligible_rules(now, i))]
    activations = {(x.rule_id, _utc(x.start)): x for x in shown}
    records = (suppression_for(x, i, now) for x in activations.values())
    return tuple(r for r in records if r is not None)


def _timed_next(rule: Rule, now: datetime, floor: datetime, i: Inputs) -> tuple[datetime, Window] | None:
    trigger = rule.trigger
    assert not isinstance(trigger, UNTIMED)
    for window in _upcoming_windows(trigger, floor, i.sun, i.tz):
        clipped = Window(max(window.start, floor), window.end)
        first = _first_active(rule.active_hours, clipped, i.tz)
        if first is None or first <= now or _suppressed(rule.id, window.start, first, i.suppressions):
            continue
        return first, window
    return None


@dataclass(frozen=True)
class Outlook:
    """When an enabled rule can next start: an instant for sun and schedule rules, None for an
    HA or Now Playing rule (it waits on its sensor or Apple TV) or when nothing is found within the search horizon."""

    rule_id: str
    at: datetime | None


def rule_outlook(now: datetime, i: Inputs) -> tuple[Outlook, ...]:
    """Every enabled rule whose source exists, in priority order, for the dashboard's Up next."""
    now = _utc(now)
    floor = max(now, i.skip_until) if i.skip_until is not None else now
    out = []
    for rule in i.settings.rules:
        if not rule.enabled or i.settings.source(rule.source_id) is None:
            continue
        if isinstance(rule.trigger, UNTIMED):
            out.append(Outlook(rule.id, None))
            continue
        found = _timed_next(rule, now, floor, i)
        out.append(Outlook(rule.id, None if found is None else found[0]))
    return tuple(out)


def next_fire(now: datetime, i: Inputs, playing_rule_id: str | None = None) -> NextFire | None:
    """The next rule expected to start, for the dashboard: the earliest timed rule, else the
    first HA rule (other than the one playing) as 'waiting on sensor'."""
    now = _utc(now)
    if not i.settings.enabled:
        return None
    floor = max(now, i.skip_until) if i.skip_until is not None else now
    best: tuple[datetime, Rule, Window] | None = None
    waiting: Rule | None = None
    for rule in i.settings.rules:
        if not rule.enabled or i.settings.source(rule.source_id) is None:
            continue
        if isinstance(rule.trigger, UNTIMED):
            if waiting is None and rule.id != playing_rule_id:
                waiting = rule
            continue
        found = _timed_next(rule, now, floor, i)
        if found is not None and (best is None or found[0] < best[0]):
            best = (found[0], rule, found[1])
    if best is not None:
        return NextFire(best[1].id, best[1].name, best[0], best[2])
    if waiting is not None:
        return NextFire(waiting.id, waiting.name, None, None)
    return None
