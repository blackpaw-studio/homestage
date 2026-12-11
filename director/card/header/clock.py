"""The header clock: the slot it reserves and the pose it takes (centred when idle, at the margin when docked)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, tzinfo

from director.card.fonts import SEMIBOLD
from director.card.format import wall_clock
from director.card.header.tokens import CLOCK_BASE, CLOCK_PX, FRAME, MARGIN
from director.card.header.type import Glyph, figure_w, measure, numeric

CLOCK_WEIGHT = SEMIBOLD


@dataclass(frozen=True)
class Slot:
    """The time as shown, and the width reserved for it: the hour as shown, a colon and the two widest digits, so
    anything laid out beside the clock moves only when the hour gains or loses a digit."""

    text: str
    width: float


@dataclass(frozen=True)
class ClockPose:
    text: str
    x: float
    anchor: str  # "m" (centred on x) or "l" (starting at x)
    base: float = CLOCK_BASE
    px: float = CLOCK_PX
    weight: int = CLOCK_WEIGHT


def slot_width(text: str) -> float:
    """The width reserved for the time `text`: its hour as shown, a colon and the two widest digits."""
    hour = text.split(":")[0]
    return measure(hour, CLOCK_PX, CLOCK_WEIGHT) + measure(":", CLOCK_PX, CLOCK_WEIGHT) \
        + 2 * figure_w(CLOCK_PX, CLOCK_WEIGHT)


def clock_slot(now: datetime, tz: tzinfo) -> Slot:
    text = wall_clock(now, tz)
    return Slot(text, slot_width(text))


def clock_pose(slot: Slot, docked: bool) -> ClockPose:
    return ClockPose(slot.text, MARGIN, "l") if docked else ClockPose(slot.text, FRAME / 2, "m")


def clock_glyphs(pose: ClockPose) -> tuple[Glyph, ...]:
    """Proportional digits (a clock isn't a counter), colon lifted."""
    return numeric(pose.x, pose.base, pose.px, pose.weight, pose.text, pose.anchor, tabular=False)
