"""Whether a briefing card exists: what it reads is fetched only then."""

from __future__ import annotations

from director.rules import CardSource
from director.settings import EffectiveSettings


def wants_briefing(settings: EffectiveSettings) -> bool:
    """Playing or not, so the editor's preview has data."""
    return any(isinstance(s, CardSource) and s.card.layout == "briefing" for s in settings.sources)
