"""Sources and rules: the wire/file models and their field-level limits.

Frozen pydantic throughout. Patches (`SourcePatch`, `RulePatch`) are what a client
sends: `id` is null for a new item. `Source` and `Rule` are the saved forms with
server-generated ids. Cross-item checks (references, limits, frames) live in
director.settings.validate.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import time
from typing import TYPE_CHECKING, Annotated, ClassVar, Literal, Union

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    StringConstraints,
    Tag,
    ValidationInfo,
    field_validator,
    model_validator,
)

from director.config import CropConfig
from director.sports.ids import SPORTS_DOMAIN, SPORTS_FORM, parse_sports_id

if TYPE_CHECKING:
    from director.ha import EntityData

MAX_OFFSET_MIN = 240
MAX_HOLD_MIN = 120
MAX_CAP_MIN = 720
MAX_EXPIRY_MIN = 1440
DEFAULT_HOLD_MIN = 5
MAX_NAME_LENGTH = 60
MAX_URL_LENGTH = 2048
MAX_CARD_TITLE = 60
MAX_CARD_LABEL = 30
MAX_CARD_FIELDS = 8
MAX_EVENT_NAME = 24
MAX_EVENT_AGE = 120
MAX_EVENT_MESSAGES = 40
MAX_EVENT_MESSAGE = 100
DEFAULT_PLAYBACK_DELAY_S = 5  # how far behind the wall clock a card is seen
MAX_PLAYBACK_DELAY_S = 30
MAX_BRIEFING_ITEMS = 3
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cs", "Zl", "Zp"})  # controls, lone surrogates, line and paragraph breaks
IMAGE_DOMAINS = ("image", "camera")
CAMERA_DOMAIN = "camera"
MAX_STATUS_VALUE = 64
MAX_STATUS_PHASES = 32
MAX_PROGRESS_DETAILS = 3
SLUG_MAX = 40
MIN_SHOW_FOR_S = 10
MAX_SHOW_FOR_S = 600
DEFAULT_SHOW_FOR_S = 30
MAX_EVENT_TYPES = 16
MAX_EVENT_TYPE_LENGTH = 40
HA_EVENT_DOMAINS = ("event", "binary_sensor")
UNSETTLED_STATES = frozenset({"unknown", "unavailable"})
MAX_TRIGGER_APPS = 50
_SLUG_BASE_MAX = SLUG_MAX - 4  # room for a "-NN" collision suffix

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
Day = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
SunEvent = Literal["sunrise", "sunset", "golden_hour_morning", "golden_hour_evening"]
INSTANT_EVENTS = frozenset({"sunrise", "sunset"})

Name = Annotated[StrictStr, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME_LENGTH)]
HHMM = Annotated[StrictStr, StringConstraints(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]
SlugId = Annotated[StrictStr, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=64)]
EntityId = Annotated[StrictStr, StringConstraints(pattern=r"^[a-z0-9_]+\.[a-z0-9_]+$", max_length=255)]
Offset = Annotated[StrictInt, Field(ge=-MAX_OFFSET_MIN, le=MAX_OFFSET_MIN)]
Number = Annotated[StrictFloat | StrictInt, Field(allow_inf_nan=False)]
CardTitle = Annotated[StrictStr, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_CARD_TITLE)]
CardLabel = Annotated[StrictStr, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_CARD_LABEL)]
AttributeName = Annotated[StrictStr, StringConstraints(pattern=r"^[a-z0-9_]{1,64}$")]
BundleId = Annotated[StrictStr, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")]
CameraEntityId = Annotated[StrictStr, StringConstraints(pattern=r"^camera\.[a-z0-9_]+$", max_length=255)]
MediaPlayerId = Annotated[StrictStr, StringConstraints(pattern=r"^media_player\.[a-z0-9_]+$", max_length=255)]
# What an HA player's trigger matches: its app id or its app name, so any printable text, no control chars.
AppKey = Annotated[StrictStr, StringConstraints(pattern=r"^[^\x00-\x1f\x7f]{1,64}$")]


def parse_hhmm(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CropPatch(_Model):
    """The wire crop: a square at (x, y) of side `size`, in source pixels."""

    x: StrictInt
    y: StrictInt
    size: StrictInt


class SunTrigger(_Model):
    type: Literal["sun"]
    event: SunEvent
    start_offset_min: Offset
    end_offset_min: Offset

    @model_validator(mode="after")
    def _instant_window_not_empty(self) -> "SunTrigger":
        if self.event in INSTANT_EVENTS and self.start_offset_min >= self.end_offset_min:
            raise ValueError("the start offset must be before the end offset")
        return self


class ScheduleTrigger(_Model):
    type: Literal["schedule"]
    days: tuple[Day, ...] = Field(min_length=1, max_length=7)
    start: HHMM
    end: HHMM

    @field_validator("days")
    @classmethod
    def _unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("days must not repeat")
        return value

    @model_validator(mode="after")
    def _not_empty(self) -> "ScheduleTrigger":
        if self.start == self.end:
            raise ValueError("start and end must differ")
        return self


MAX_ANY_OF = 16
MAX_ANY_OF_LENGTH = 64
AnyOfValue = Annotated[StrictStr, StringConstraints(min_length=1, max_length=MAX_ANY_OF_LENGTH)]


class Match(_Model):
    """Exactly one of equals (a state string), any_of (a set of state strings), above or below
    (strict numeric comparisons)."""

    equals: Annotated[StrictStr, StringConstraints(min_length=1, max_length=255)] | None = None
    any_of: Annotated[tuple[AnyOfValue, ...], Field(min_length=1, max_length=MAX_ANY_OF)] | None = None
    above: Number | None = None
    below: Number | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> "Match":
        if sum(v is not None for v in (self.equals, self.any_of, self.above, self.below)) != 1:
            raise ValueError("needs exactly one of equals, any_of, above or below")
        return self

    def matches(self, state: str | None) -> bool:
        if state is None:
            return False
        if self.equals is not None:
            return state == self.equals
        if self.any_of is not None:
            return state in self.any_of
        try:
            value = float(state)
        except ValueError:
            return False
        if value != value or value in (float("inf"), float("-inf")):
            return False
        return value > self.above if self.above is not None else value < self.below  # type: ignore[operator]

    def to_dict(self) -> dict:
        data = self.model_dump(exclude_none=True)
        if self.any_of is not None:
            data["any_of"] = list(self.any_of)
        return data


class Expiry(_Model):
    """End a trigger `after_min` minutes after the moment a timestamp entity (or one of its attributes) holds,
    read live: a missing or unparseable value never expires."""

    entity: EntityId
    attribute: Annotated[StrictStr, StringConstraints(min_length=1, max_length=255)] | None = None
    after_min: Annotated[StrictInt, Field(ge=0, le=MAX_EXPIRY_MIN)]


class HaStateTrigger(_Model):
    type: Literal["ha_state"]
    entity_id: EntityId
    match: Match
    hold_after_min: Annotated[StrictInt, Field(ge=0, le=MAX_HOLD_MIN)] = DEFAULT_HOLD_MIN
    max_min: Annotated[StrictInt, Field(ge=1, le=MAX_CAP_MIN)] | None = None
    expires: Expiry | None = None


class _PlayerKey(_Model):
    """Exactly one of an Apple TV (`device_id`) or a Home Assistant media player (`entity_id`)."""

    device_id: SlugId | None = None
    entity_id: MediaPlayerId | None = None

    @model_validator(mode="after")
    def _exactly_one_player(self) -> "_PlayerKey":
        if (self.device_id is None) == (self.entity_id is None):
            raise ValueError("needs exactly one of device_id (an Apple TV) or entity_id (an HA media player)")
        return self

    @property
    def key(self) -> str:
        """The player's id: the Apple TV slug or the HA entity id (they cannot collide: slugs have no dots)."""
        return self.device_id if self.device_id is not None else self.entity_id  # type: ignore[return-value]

    def key_dict(self) -> dict[str, str]:
        """Only the key that is set, so an Apple TV keeps the shape it had before HA players existed."""
        return {"device_id": self.device_id} if self.device_id is not None else {"entity_id": self.entity_id}


class _AppleTvApps(_Model):
    apps: tuple[BundleId, ...]


class NowPlayingTrigger(_PlayerKey):
    """Matches while the player plays, in one of `apps` or any app when empty.

    For an Apple TV, `apps` are MRP bundle ids; for an HA player, its app id or app name.
    """

    type: Literal["now_playing"]
    apps: tuple[AppKey, ...] = Field(default=(), max_length=MAX_TRIGGER_APPS)
    hold_after_min: Annotated[StrictInt, Field(ge=0, le=MAX_HOLD_MIN)] = DEFAULT_HOLD_MIN
    max_min: Annotated[StrictInt, Field(ge=1, le=MAX_CAP_MIN)] | None = None

    @field_validator("apps")
    @classmethod
    def _unique_apps(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("apps must not repeat")
        return value

    @model_validator(mode="after")
    def _apple_tv_apps_are_bundle_ids(self) -> "NowPlayingTrigger":
        if self.device_id is not None:
            # Raised as a nested ValidationError, so the error keeps its `apps.<i>` path and pattern message.
            _AppleTvApps(apps=self.apps)
        return self


WeatherCondition = Literal["alert", "raining", "rain_within"]
WeatherSeverity = Literal["moderate", "severe", "extreme"]
DEFAULT_WEATHER_SEVERITY: WeatherSeverity = "severe"
DEFAULT_WITHIN_MIN = 30
MIN_WITHIN_MIN = 5
MAX_WITHIN_MIN = 60  # the rain feed covers an hour


class WeatherTrigger(_Model):
    """A built-in weather source as a trigger, no Home Assistant needed: an NWS alert at or above `min_severity`
    (`alert`), rain now (`raining`), or rain now or within `within_min` minutes (`rain_within`).

    Only the field a condition uses may be set: an omitted one is filled with its default, so the omitted and the
    explicit form are one trigger (triggers key the hold history)."""

    type: Literal["weather"]
    condition: WeatherCondition
    min_severity: WeatherSeverity | None = None  # alert only
    within_min: Annotated[StrictInt, Field(ge=MIN_WITHIN_MIN, le=MAX_WITHIN_MIN)] | None = None  # rain_within only
    hold_after_min: Annotated[StrictInt, Field(ge=0, le=MAX_HOLD_MIN)] = DEFAULT_HOLD_MIN
    max_min: Annotated[StrictInt, Field(ge=1, le=MAX_CAP_MIN)] | None = None

    @model_validator(mode="before")
    @classmethod
    def _fill_defaults(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        defaults = {"alert": ("min_severity", DEFAULT_WEATHER_SEVERITY),
                    "rain_within": ("within_min", DEFAULT_WITHIN_MIN)}.get(data.get("condition"))
        if defaults is None or data.get(defaults[0]) is not None:
            return data
        return {**data, defaults[0]: defaults[1]}

    @field_validator("min_severity", "within_min")
    @classmethod
    def _only_for_its_condition(cls, value: object, info: ValidationInfo) -> object:
        owner = {"min_severity": "alert", "within_min": "rain_within"}[info.field_name]
        condition = info.data.get("condition")
        if value is not None and condition is not None and condition != owner:
            raise ValueError(f"only applies to the {owner} condition")
        return value


class SportsTrigger(_Model):
    """A built-in team's game: active while its state is `IN` (live), not during the final linger. It shares the held
    path with a fixed zero hold and no cap, so the activation ends the tick the game stops being live."""

    type: Literal["sports"]
    team: StrictStr
    hold_after_min: ClassVar[int] = 0
    max_min: ClassVar[int | None] = None

    @field_validator("team")
    @classmethod
    def _built_in_team(cls, value: str) -> str:
        if parse_sports_id(value) is None:
            raise ValueError(SPORTS_FORM)
        return value


EventType = Annotated[StrictStr, StringConstraints(min_length=1, max_length=MAX_EVENT_TYPE_LENGTH)]


class HaEventTrigger(_Model):
    """A pop-up: an HA `event.*` entity firing, or a `binary_sensor.*` turning on, shows the rule's source for
    `show_for_s` seconds. Fire times are runtime state (see evaluator.PopUp), so it is not a held trigger.

    `event_types` filters an event entity by its `event_type` attribute: null matches every type."""

    type: Literal["ha_event"]
    entity_id: EntityId
    event_types: tuple[EventType, ...] | None = Field(default=None, min_length=1, max_length=MAX_EVENT_TYPES)
    show_for_s: Annotated[StrictInt, Field(ge=MIN_SHOW_FOR_S, le=MAX_SHOW_FOR_S)] = DEFAULT_SHOW_FOR_S

    @field_validator("event_types")
    @classmethod
    def _trimmed_types(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        """Surrounding whitespace is dropped, so a whitespace-only type is as empty as "" and is rejected."""
        if value is None:
            return None
        trimmed = tuple(t.strip() for t in value)
        if any(not t for t in trimmed):
            raise ValueError("an event type can't be blank")
        return trimmed

    @model_validator(mode="after")
    def _domain_and_types(self) -> "HaEventTrigger":
        domain = self.entity_id.partition(".")[0]
        if domain not in HA_EVENT_DOMAINS:
            raise ValueError("must be an event.* or binary_sensor.* entity")
        if domain != "event" and self.event_types is not None:
            raise ValueError("event types only apply to an event entity")
        return self

    def fires(self, before: "EntityData | None", after: "EntityData") -> bool:
        """Whether the change `before` -> `after` is a fire. Not a fire: a snapshot (no `before`), a move to or from
        `unavailable`, a move to `unknown`, or a binary_sensor leaving `unknown`. An event entity's first event after
        `unknown` (just created, or reset by HA) is one."""
        if before is None or before.state == "unavailable" or after.state in UNSETTLED_STATES:
            return False
        if self.entity_id.startswith("binary_sensor."):
            return after.state == "on" and before.state not in UNSETTLED_STATES and before.state != "on"
        if after.state == before.state:
            return False
        return self.event_types is None or after.attributes.get("event_type") in self.event_types


# The triggers the shared evaluator path holds after they stop matching (hold, cap, re-arm).
HeldTrigger = HaStateTrigger | NowPlayingTrigger | WeatherTrigger | SportsTrigger

Trigger = Annotated[Union[SunTrigger, ScheduleTrigger, HaStateTrigger, NowPlayingTrigger, WeatherTrigger,
                          SportsTrigger, HaEventTrigger],
                    Field(discriminator="type")]


class ActiveHours(_Model):
    start: HHMM
    end: HHMM

    @model_validator(mode="after")
    def _not_empty(self) -> "ActiveHours":
        if self.start == self.end:
            raise ValueError("start and end must differ")
        return self


class _RuleFields(_Model):
    name: Name
    enabled: StrictBool
    source_id: SlugId
    trigger: Trigger
    active_hours: ActiveHours | None = None
    # "takeover" owns the screen whenever it is eligible; "rotate" shares it with other rotate rules.
    mode: Literal["takeover", "rotate"] = "takeover"

    @model_validator(mode="after")
    def _no_built_in_scores(self) -> "_RuleFields":
        """HA has no `sports.*` entities, so an `ha_state` trigger naming one could never match."""
        if isinstance(self.trigger, HaStateTrigger) and self.trigger.entity_id.partition(".")[0] == SPORTS_DOMAIN:
            raise ValueError("a built-in team can't be an HA state: use the Team game is live trigger")
        return self


class RulePatch(_RuleFields):
    id: SlugId | None = None


class Rule(_RuleFields):
    id: SlugId


class CardField(_Model):
    """One line on a card: the entity's state, or the named attribute."""

    label: CardLabel
    entity_id: EntityId
    attribute: AttributeName | None = None


class CardMap(_Model):
    """Any entity with latitude/longitude attributes; home is HA's configured location."""

    tracker_entity: EntityId


Phase = Literal["preparing", "picking_up", "on_the_way", "nearby", "at_door"]
StatusValue = Annotated[StrictStr, StringConstraints(min_length=1, max_length=MAX_STATUS_VALUE)]


class DeliveryRoles(_Model):
    """Which field plays each part on the delivery card, by index into `Card.fields`."""

    status: StrictInt
    eta: StrictInt
    origin: StrictInt | None = None
    pin: StrictInt | None = None

    def indices(self) -> tuple[int, ...]:
        return tuple(i for i in (self.status, self.eta, self.origin, self.pin) if i is not None)


class DeliveryCard(_Model):
    """The delivery layout's config: field roles, and the order-status values mapped to phases."""

    roles: DeliveryRoles
    status_phases: dict[StatusValue, Phase] = Field(default_factory=dict, max_length=MAX_STATUS_PHASES)


class ProgressRoles(_Model):
    """Which field plays each part on the progress card, by index into `Card.fields`."""

    end: StrictInt
    start: StrictInt | None = None
    percent: StrictInt | None = None
    details: tuple[StrictInt, ...] = Field(default=(), max_length=MAX_PROGRESS_DETAILS)

    def indices(self) -> tuple[int, ...]:
        return tuple(i for i in (self.end, self.start, self.percent, *self.details) if i is not None)


class EventPlayer(_PlayerKey):
    """The player whose song an event card shows."""


def _message(value: str) -> str:
    text = " ".join(value.split())
    if not text:
        raise ValueError("a message can't be blank")
    if len(text) > MAX_EVENT_MESSAGE:
        raise ValueError(f"keep each message to {MAX_EVENT_MESSAGE} characters")
    if any(unicodedata.category(ch) in _HIDDEN_CATEGORIES for ch in text):
        raise ValueError("a message can't have hidden characters")
    return text


class EventCard(_Model):
    """The event layout's config: what is being celebrated. A birthday says for whom, which player's song to show and
    the messages that take turns in small print. New Year takes only the entity that says to celebrate, and how long
    the picture takes to be seen."""

    type: Literal["birthday", "new_year"]
    name: StrictStr = Field(default="", validate_default=True)  # a birthday needs one
    age: int | None = None
    player: EventPlayer | None = None
    messages: tuple[Annotated[StrictStr, AfterValidator(_message)], ...] = Field(default=(),
                                                                                max_length=MAX_EVENT_MESSAGES)
    entity: EntityId | None = None
    playback_delay_s: int | float = DEFAULT_PLAYBACK_DELAY_S

    @field_validator("name")
    @classmethod
    def _short_printable_name(cls, value: str, info: ValidationInfo) -> str:
        name = value.strip()
        if info.data.get("type") == "new_year":
            if name:
                raise ValueError("New Year takes no name")
            return name
        if not name:
            raise ValueError("type a name")
        if len(name) > MAX_EVENT_NAME:
            raise ValueError(f"keep the name to {MAX_EVENT_NAME} characters")
        if any(unicodedata.category(ch) in _HIDDEN_CATEGORIES for ch in name):
            raise ValueError("the name can't have line breaks or other hidden characters")
        return name

    @field_validator("age", mode="before")
    @classmethod
    def _whole_age(cls, value: object) -> object:
        if value is not None and (type(value) is not int or not 1 <= value <= MAX_EVENT_AGE):
            raise ValueError(f"age must be a whole number from 1 to {MAX_EVENT_AGE}, or left empty")
        return value

    @field_validator("playback_delay_s", mode="before")
    @classmethod
    def _delay_in_range(cls, value: object) -> object:
        if type(value) not in (int, float) or not 0 <= value <= MAX_PLAYBACK_DELAY_S:  # NaN is in no range
            raise ValueError(f"the delay must be from 0 to {MAX_PLAYBACK_DELAY_S} seconds")
        return value

    @field_validator("age", "player", "messages")
    @classmethod
    def _for_a_birthday(cls, value: object, info: ValidationInfo) -> object:
        if info.data.get("type") == "new_year" and value not in (None, ()):
            raise ValueError("only a birthday takes this")
        return value

    @field_validator("entity", "playback_delay_s")
    @classmethod
    def _for_new_year(cls, value: object, info: ValidationInfo) -> object:
        if info.data.get("type") == "birthday" and value not in (None, DEFAULT_PLAYBACK_DELAY_S):
            raise ValueError("only New Year takes this")
        return value


class BriefingItem(_Model):
    """A Home Assistant entity the briefing card lists. With no label its value shows alone."""

    entity_id: EntityId
    label: CardLabel | None = None


class BriefingCard(_Model):
    """The briefing layout's config: the unit temperatures show in, and the picked Home Assistant items."""

    temperature_unit: Literal["fahrenheit", "celsius"]
    items: tuple[BriefingItem, ...] = Field(default=(), max_length=MAX_BRIEFING_ITEMS)

    @field_validator("items")
    @classmethod
    def _each_entity_once(cls, value: tuple[BriefingItem, ...]) -> tuple[BriefingItem, ...]:
        if len({item.entity_id for item in value}) != len(value):
            raise ValueError("list each entity once")
        return value


class Card(_Model):
    title: CardTitle
    fields: tuple[CardField, ...] = Field(default=(), max_length=MAX_CARD_FIELDS)
    highlight_field: StrictInt | None = None
    image_entity: EntityId | None = None
    # Which square of the picture a progress card shows, in the picture's pixels (like a stream's crop).
    # None: the centred cover crop.
    image_crop: CropPatch | None = None
    map: CardMap | None = None
    layout: Literal["info", "delivery", "progress", "agenda", "event", "briefing"] = "info"
    event: EventCard | None = None
    delivery: DeliveryCard | None = None
    progress: ProgressRoles | None = None
    briefing: BriefingCard | None = None

    @model_validator(mode="after")
    def _roles_match_layout(self) -> "Card":
        if self.layout == "event" and self.event is None:
            raise ValueError("an event card needs its event details")
        if self.layout != "event" and self.event is not None:
            raise ValueError("only an event card takes event details")
        if self.layout == "briefing" and self.briefing is None:
            raise ValueError("a briefing card needs its briefing settings")
        if self.layout != "briefing" and self.briefing is not None:
            raise ValueError("only a briefing card takes briefing settings")
        for layout, roles in (("delivery", self.delivery), ("progress", self.progress)):
            if self.layout == layout and roles is None:
                raise ValueError(f"a {layout} card needs its {layout} roles")
            if self.layout != layout and roles is not None:
                raise ValueError(f"only a {layout} card takes {layout} roles")
        if self.image_crop is not None and (self.image_entity is None or self.layout != "progress"):
            raise ValueError("an image crop needs a progress card with an image")
        if self.delivery is not None and any(not 0 <= i < len(self.fields) for i in self.delivery.roles.indices()):
            raise ValueError("every delivery role must point at one of the fields")
        if self.progress is not None:
            if any(not 0 <= i < len(self.fields) for i in self.progress.indices()):
                raise ValueError("every progress role must point at one of the fields")
            if len(set(self.progress.details)) != len(self.progress.details):
                raise ValueError("progress details must not repeat a field")
        return self

    @field_validator("highlight_field")
    @classmethod
    def _highlight_in_range(cls, value: int | None, info: ValidationInfo) -> int | None:
        fields = info.data.get("fields")
        if value is not None and fields is not None and not 0 <= value < len(fields):
            raise ValueError("must point at one of the fields")
        return value

    @field_validator("image_entity")
    @classmethod
    def _image_domain(cls, value: str | None) -> str | None:
        if value is not None and value.split(".", 1)[0] not in IMAGE_DOMAINS:
            raise ValueError("must be an image.* or camera.* entity")
        return value


def is_camera_entity(entity_id: str | None) -> bool:
    return entity_id is not None and entity_id.split(".", 1)[0] == CAMERA_DOMAIN


HeaderPosition = Literal["top", "bottom"]


class StreamOverlay(_Model):
    """A progress card drawn as a frosted panel (and the clock) over a stream's video.

    The card's `image_entity` is ignored: the video is the picture."""

    card: Card

    @field_validator("card")
    @classmethod
    def _progress_only(cls, value: Card) -> Card:
        if value.layout != "progress":
            raise ValueError("an overlay card must use the progress layout")
        return value


class _StreamVideo(_Model):
    """Where a stream's video comes from: exactly one of a URL or an HA camera entity."""

    url: StrictStr | None = None
    camera_entity: CameraEntityId | None = None
    overlay: StreamOverlay | None = None
    clock: StrictBool = True  # the shared header's clock; off leaves the header empty (until activities show)
    header_position: HeaderPosition = "top"  # which edge of the video the shared header sits on

    @model_validator(mode="after")
    def _exactly_one_video(self) -> "_StreamVideo":
        if (self.url is None) == (self.camera_entity is None):
            raise ValueError("needs exactly one of url or camera_entity")
        return self

    @model_validator(mode="after")
    def _bottom_header_leaves_the_panel_alone(self) -> "_StreamVideo":
        if self.header_position == "bottom" and self.overlay is not None:
            raise ValueError("a bottom header can't be combined with an overlay: both want the bottom of the frame")
        return self

    @property
    def video_key(self) -> str:
        """The URL, or the camera entity: what a stream's frame size is keyed by."""
        return self.url if self.url is not None else self.camera_entity  # type: ignore[return-value]


class StreamSourcePatch(_StreamVideo):
    id: SlugId | None = None
    name: Name
    kind: Literal["stream"] = "stream"
    crop: CropPatch | None = None


class CardSourcePatch(_Model):
    id: SlugId | None = None
    name: Name
    kind: Literal["card"]
    card: Card
    clock: StrictBool = True


class NowPlaying(_PlayerKey):
    """The player a Now Playing source draws: an Apple TV or an HA media player."""


class NowPlayingSourcePatch(_Model):
    id: SlugId | None = None
    name: Name
    kind: Literal["now_playing"]
    now_playing: NowPlaying
    clock: StrictBool = True


class StreamSource(_StreamVideo):
    id: SlugId
    name: Name
    kind: Literal["stream"] = "stream"
    crop: CropConfig | None = None


class CardSource(_Model):
    id: SlugId
    name: Name
    kind: Literal["card"]
    card: Card
    clock: StrictBool = True


class NowPlayingSource(_Model):
    """Drawn by the director from what an Apple TV or HA media player plays: no URL and no crop."""

    id: SlugId
    name: Name
    kind: Literal["now_playing"]
    now_playing: NowPlaying
    clock: StrictBool = True


SOURCE_KINDS = ("stream", "card", "now_playing")
_KIND_ERROR = "kind must be 'stream', 'card' or 'now_playing'"


def _source_kind(value: object) -> str | None:
    """The union tag; a source saved before cards existed has no `kind` and is a stream."""
    kind = value.get("kind", "stream") if isinstance(value, dict) else getattr(value, "kind", None)
    return kind if kind in SOURCE_KINDS else None


SourcePatch = Annotated[
    Union[Annotated[StreamSourcePatch, Tag("stream")], Annotated[CardSourcePatch, Tag("card")],
          Annotated[NowPlayingSourcePatch, Tag("now_playing")]],
    Discriminator(_source_kind, custom_error_type="source_kind", custom_error_message=_KIND_ERROR),
]
Source = Annotated[
    Union[Annotated[StreamSource, Tag("stream")], Annotated[CardSource, Tag("card")],
          Annotated[NowPlayingSource, Tag("now_playing")]],
    Discriminator(_source_kind, custom_error_type="source_kind", custom_error_message=_KIND_ERROR),
]


def trigger_to_dict(trigger: SunTrigger | ScheduleTrigger | HaStateTrigger | NowPlayingTrigger | WeatherTrigger
                    | SportsTrigger | HaEventTrigger) -> dict:
    if isinstance(trigger, HaEventTrigger):
        types = None if trigger.event_types is None else list(trigger.event_types)
        return {"type": trigger.type, "entity_id": trigger.entity_id, "event_types": types,
                "show_for_s": trigger.show_for_s}
    if isinstance(trigger, SportsTrigger):
        return {"type": trigger.type, "team": trigger.team}
    if isinstance(trigger, WeatherTrigger):
        own = {"min_severity": trigger.min_severity} if trigger.condition == "alert" else {}
        own = {"within_min": trigger.within_min} if trigger.condition == "rain_within" else own
        return {"type": trigger.type, "condition": trigger.condition, **own,
                "hold_after_min": trigger.hold_after_min, "max_min": trigger.max_min}
    if isinstance(trigger, NowPlayingTrigger):
        return {"type": trigger.type, **trigger.key_dict(), "apps": list(trigger.apps),
                "hold_after_min": trigger.hold_after_min, "max_min": trigger.max_min}
    data = trigger.model_dump()
    if isinstance(trigger, ScheduleTrigger):
        data["days"] = list(trigger.days)
    if isinstance(trigger, HaStateTrigger):
        data["match"] = trigger.match.to_dict()
        if trigger.expires is None:
            del data["expires"]
    return data


def rule_to_dict(rule: Rule) -> dict:
    """`mode` is left out when it is the default, so rules saved before rotation keep their shape."""
    data = {
        "id": rule.id,
        "name": rule.name,
        "enabled": rule.enabled,
        "source_id": rule.source_id,
        "trigger": trigger_to_dict(rule.trigger),
        "active_hours": None if rule.active_hours is None else rule.active_hours.model_dump(),
    }
    return {**data, "mode": rule.mode} if rule.mode != "takeover" else data


def _event_to_dict(event: EventCard) -> dict:
    """Unset `age`, `player` and `messages` are left out, and the player is written with only the key that is set.
    New Year has settings of its own and none of a birthday's."""
    if event.type == "new_year":
        return {"type": event.type, "entity": event.entity, "playback_delay_s": event.playback_delay_s}
    age = {} if event.age is None else {"age": event.age}
    player = {} if event.player is None else {"player": event.player.key_dict()}
    messages = {"messages": list(event.messages)} if event.messages else {}
    return {"type": event.type, "name": event.name, **age, **player, **messages}


def card_to_dict(card: Card) -> dict:
    """An info card keeps the shape it had before layouts existed: no `layout`, `delivery` or `progress`
    keys. Any other card carries only its own layout's block."""
    data = card.model_dump(mode="json")
    if card.image_crop is None:
        del data["image_crop"]  # cards saved before crops existed keep their shape
    if card.layout == "info":
        del data["layout"]
    for layout in ("delivery", "progress", "event", "briefing"):
        if card.layout != layout:
            del data[layout]
    if card.event is not None:
        data["event"] = _event_to_dict(card.event)
    return data


def source_to_dict(source: StreamSource | CardSource | NowPlayingSource) -> dict:
    """`clock` is left out when it is on, so sources saved before the toggle keep their shape."""
    clock = {} if source.clock else {"clock": False}
    if isinstance(source, CardSource):
        return {"id": source.id, "name": source.name, "kind": "card", "card": card_to_dict(source.card), **clock}
    if isinstance(source, NowPlayingSource):
        return {"id": source.id, "name": source.name, "kind": "now_playing",
                "now_playing": source.now_playing.key_dict(), **clock}
    crop = source.crop
    video = {"url": source.url} if source.url is not None else {"camera_entity": source.camera_entity}
    overlay = {} if source.overlay is None else {"overlay": {"card": card_to_dict(source.overlay.card)}}
    position = {} if source.header_position == "top" else {"header_position": source.header_position}
    return {
        "id": source.id,
        "name": source.name,
        "kind": "stream",
        **video,
        "crop": None if crop is None else {"x": crop.x, "y": crop.y, "size": crop.w},
        **overlay,
        **position,
        **clock,
    }


_NON_SLUG = re.compile(r"[^a-z0-9]+")


def slugify(name: str, taken: frozenset[str], fallback: str = "item") -> str:
    """A stable id from a name: lowercase ascii words joined by '-', suffixed -2, -3 … on collision."""
    base = _NON_SLUG.sub("-", name.lower())[:_SLUG_BASE_MAX].strip("-") or fallback
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"
