"""The event card's saved settings as the renderer's `EventSpec`."""

from __future__ import annotations

from director.card.event.model import EventSpec
from director.rules import Card


def event_spec(card: Card) -> EventSpec:
    """What an event card shows. `card` must use the event layout."""
    event = card.event
    if event is None:
        raise ValueError("not an event card")
    player = None if event.player is None else event.player.key
    return EventSpec(name=event.name, age=event.age, player=player, kind=event.type,
                     messages=event.messages, entity=event.entity, playback_delay_s=event.playback_delay_s)
