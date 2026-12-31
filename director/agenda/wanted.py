"""Whether anything reads `agenda.today`: an unwanted agenda is not fetched."""

from __future__ import annotations

from director.activities.model import AGENDA_TODAY
from director.briefing.wanted import wants_briefing
from director.rules import CardSource, HaStateTrigger
from director.settings import EffectiveSettings, card_entities


def wants_agenda(settings: EffectiveSettings) -> bool:
    """Calendars are listed and an enabled rule reads `agenda.today`, an enabled activity does, or a card does
    (a briefing card reads the calendars through its own virtual entity)."""
    if not (settings.calendars or settings.calendar_sources):
        return False
    rules = any(r.enabled and isinstance(r.trigger, HaStateTrigger) and r.trigger.entity_id == AGENDA_TODAY
                for r in settings.rules)
    activities = any(a.enabled and AGENDA_TODAY in a.entities for a in settings.activities)
    cards = any(AGENDA_TODAY in card_entities(s.card) for s in settings.sources if isinstance(s, CardSource))
    return rules or activities or cards or wants_briefing(settings)
