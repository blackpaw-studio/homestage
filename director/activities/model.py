"""The activity model: the wire and file shapes of the `activities` list in settings.

An activity reads one Home Assistant entity and draws it with a template. `template` is a discriminated union, so
each template carries only its own options. `active_when` reuses the rule trigger's `ha_state` model but evaluates
only `entity_id` and `match`: an activity shows while it holds, with no hold-over or cap.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal, Union

from pydantic import Field, StrictBool, StrictStr, StringConstraints, field_validator, model_validator

from director.rules import (
    DEFAULT_HOLD_MIN,
    AttributeName,
    CardTitle,
    EntityId,
    HaStateTrigger,
    Name,
    SlugId,
    _Model,
    trigger_to_dict,
)
from director.sports.ids import SPORTS_DOMAIN, parse_sports_id

DEFAULT_RAIN_ATTRIBUTE = "forecast"
TEXT_SYMBOLS = ("bell", "garage", "cloud_rain")
TextSymbol = Literal["bell", "garage", "cloud_rain"]
# The text template's second line: the entity's state, the time since it last changed, or one of its attributes.
Subtitle = Annotated[StrictStr, StringConstraints(pattern=r"^(?:state|since_change|attribute:[a-z0-9_]{1,64})$")]
ATTRIBUTE_PREFIX = "attribute:"
# NWS alerts: the virtual entity the poller serves. Its domain is reserved; Home Assistant is never asked for it.
NWS_ALERTS = "nws.alerts"
# The built-in sports scores: one virtual entity per team, `sports.<league>_<ESPN team id>`.
VIRTUAL_DOMAINS = frozenset({"nws", SPORTS_DOMAIN})
SPORTS_FORM = "a built-in team is sports.<nba|nfl|mlb|nhl|wnba>_<ESPN team id>"
# The built-in rain nowcast. Home Assistant has real `weather.*` entities, so it is reserved by exact id, not domain.
WEATHER_RAIN = "weather.rain"
VIRTUAL_ENTITIES = frozenset({WEATHER_RAIN})
Severity = Literal["Extreme", "Severe", "Moderate", "Minor", "Unknown"]
SEVERITY_ORDER = ("Extreme", "Severe", "Moderate", "Minor", "Unknown")  # most severe first
_HOLD_ERROR = "an activity is active while the condition holds: hold_after_min and max_min are not supported"


class RainTemplate(_Model):
    """The next hour of rain: a per-minute precipitation list in `attribute`."""

    type: Literal["rain"]
    attribute: AttributeName = DEFAULT_RAIN_ATTRIBUTE


class TextTemplate(_Model):
    """A symbol, then a fixed title over a subtitle."""

    type: Literal["text"]
    title: CardTitle
    subtitle: Subtitle = "state"
    symbol: TextSymbol = "bell"


class ScoreTemplate(_Model):
    """A Team Tracker sensor; `note_attribute` (for example a power-play flag) shows below the status."""

    type: Literal["score"]
    note_attribute: AttributeName | None = None


class AlertTemplate(_Model):
    """National Weather Service alerts; shows the top alert at or above `min_severity`."""

    type: Literal["alert"]
    min_severity: Severity = "Moderate"


Template = Annotated[Union[RainTemplate, TextTemplate, ScoreTemplate, AlertTemplate], Field(discriminator="type")]
TEMPLATE_TYPES = ("rain", "text", "score", "alert")


class _ActivityFields(_Model):
    name: Name
    enabled: StrictBool
    entity: EntityId
    template: Template
    active_when: HaStateTrigger | None = None

    @field_validator("active_when")
    @classmethod
    def _no_hold(cls, value: HaStateTrigger | None) -> HaStateTrigger | None:
        if value is not None and (value.hold_after_min != DEFAULT_HOLD_MIN or value.max_min is not None):
            raise ValueError(_HOLD_ERROR)
        return value

    @model_validator(mode="after")
    def _built_in_teams_are_valid(self) -> "_ActivityFields":
        """A `sports.*` entity is a built-in team: score template only, and a league and a positive ESPN id."""
        if _is_sports(self.entity):
            if self.template.type != "score":
                raise ValueError("built-in scores need the score template")
            if parse_sports_id(self.entity) is None:
                raise ValueError(SPORTS_FORM)
        if self.active_when is not None and _is_sports(self.active_when.entity_id):
            if parse_sports_id(self.active_when.entity_id) is None:
                raise ValueError(SPORTS_FORM)
        return self

    @model_validator(mode="after")
    def _alert_reads_nws(self) -> "_ActivityFields":
        if self.template.type == "alert" and self.entity != NWS_ALERTS:
            raise ValueError(f"an alert activity reads {NWS_ALERTS}")
        return self


def _is_sports(entity_id: str) -> bool:
    return entity_id.partition(".")[0] == SPORTS_DOMAIN


class ActivityPatch(_ActivityFields):
    id: SlugId | None = None


class Activity(_ActivityFields):
    id: SlugId

    @property
    def entities(self) -> tuple[str, ...]:
        """Every entity this activity reads: its own, and its condition's."""
        condition = () if self.active_when is None else (self.active_when.entity_id,)
        return (self.entity, *condition)


def is_virtual(entity_id: str) -> bool:
    """True when the director serves this entity itself and Home Assistant is never asked for it."""
    return entity_id.partition(".")[0] in VIRTUAL_DOMAINS or entity_id in VIRTUAL_ENTITIES


def subtitle_attribute(subtitle: str) -> str | None:
    """The attribute a `attribute:<name>` subtitle names; None for the other kinds."""
    return subtitle.removeprefix(ATTRIBUTE_PREFIX) if subtitle.startswith(ATTRIBUTE_PREFIX) else None


def activity_to_dict(activity: Activity) -> dict:
    return {
        "id": activity.id,
        "name": activity.name,
        "enabled": activity.enabled,
        "entity": activity.entity,
        "template": activity.template.model_dump(),
        "active_when": None if activity.active_when is None else trigger_to_dict(activity.active_when),
    }
