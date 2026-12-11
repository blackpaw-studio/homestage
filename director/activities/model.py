"""The activity model: the wire and file shapes of the `activities` list in settings.

An activity reads one Home Assistant entity and draws it with a template. `template` is a discriminated union, so
each template carries only its own options. `active_when` reuses the rule trigger's `ha_state` model but evaluates
only `entity_id` and `match`: an activity shows while it holds, with no hold-over or cap.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal, Union

from pydantic import Field, StrictBool, StrictStr, StringConstraints, field_validator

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

DEFAULT_RAIN_ATTRIBUTE = "forecast"
TEXT_SYMBOLS = ("bell", "garage", "cloud_rain")
TextSymbol = Literal["bell", "garage", "cloud_rain"]
# The text template's second line: the entity's state, the time since it last changed, or one of its attributes.
Subtitle = Annotated[StrictStr, StringConstraints(pattern=r"^(?:state|since_change|attribute:[a-z0-9_]{1,64})$")]
ATTRIBUTE_PREFIX = "attribute:"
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


Template = Annotated[Union[RainTemplate, TextTemplate, ScoreTemplate], Field(discriminator="type")]
TEMPLATE_TYPES = ("rain", "text", "score")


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


class ActivityPatch(_ActivityFields):
    id: SlugId | None = None


class Activity(_ActivityFields):
    id: SlugId

    @property
    def entities(self) -> tuple[str, ...]:
        """Every entity this activity reads: its own, and its condition's."""
        condition = () if self.active_when is None else (self.active_when.entity_id,)
        return (self.entity, *condition)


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
