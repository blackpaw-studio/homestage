"""The delivery card's layout, direction C · Lock Screen.

Pure: `DeliveryContent` (already formatted strings) in, a flat tuple of draw ops out, in the
mockup's 1088 px frame. The renderer scales every number by size / 1088 and rounds once, at
paint time. Every text op is left-aligned at its advance origin and drawn at its baseline, so
centred and right-aligned runs are placed here, with the same measure the renderer draws with.
The map, markers and scrims are the renderer's; this module draws only type and the stage bar.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

from director.card.layout import GOLD, TEXT, TEXT2, Measure, Op, Rect, Text, ellipsize
from director.rules import Phase

FRAME = 1088
MARGIN = 64
CENTRE = FRAME / 2
PHASE_LABELS: dict[Phase, str] = {"preparing": "Preparing", "on_the_way": "On the way", "nearby": "Nearby",
                                  "at_door": "At the door"}
STAGES: tuple[Phase, ...] = ("preparing", "on_the_way", "nearby", "at_door")
SEP = " · "
MEDIUM, SEMIBOLD, BOLD = 500, 600, 700


class Run(NamedTuple):
    size: float
    weight: int
    base: float


CLOCK = Run(84, SEMIBOLD, 121)  # NP v3: shared by the delivery and Now Playing cards; cap top stays ~60
STATUS = Run(44, SEMIBOLD, 628)  # the phase label (gold); the detail after it is MEDIUM, text2
HERO = Run(300, BOLD, 889)
HERO_X = 52  # the hero's advance origin: the mockup's 300 px digits start 12 px left of the margin
UNIT = Run(104, SEMIBOLD, 889)  # "min"
UNIT_GAP = 20
ARRIVES = Run(48, SEMIBOLD, 967)
PIN_RIGHT = FRAME - 58  # the Nearby PIN's 300 px digits end 6 px past the margin, as in the mockup
STATUS_PIN_GAP = 32  # the status detail stops this far short of the Nearby PIN label
PROMOTED = (160, 144, 128, 112)  # no ETA: the phase label takes the hero's baseline at the first size that fits
DOOR_LABEL = Run(64, SEMIBOLD, 455)
DOOR_PIN = Run(460, BOLD, 859)
DOOR_HERE = (96, 88, 80, 72)  # no PIN at the door: "Your courier is here" at the first size that fits
DOOR_LINE = Run(48, SEMIBOLD, 971)
ATTRIBUTION = Run(15, MEDIUM, 561)
ATTRIBUTION_DOOR_BASE = 313
ATTRIBUTION_RIGHT = FRAME - 32
HERE_TEXT = "Your courier is here"
NOW_TEXT = "Now"


@dataclass(frozen=True)
class StageBar:
    x: float = 64
    w: float = 960
    bottom: float = 56
    h: float = 12
    gap: float = 10
    r: float = 6
    track: str = "#333336"  # white at 16 % flattened on bg


STAGE = StageBar()


@dataclass(frozen=True)
class DeliveryContent:
    clock: str  # "7:46"
    phase: Phase
    detail: str | None  # after the phase: restaurant, "From …" or "0.9 km away"; None draws the phase alone
    minutes: int | None  # the countdown; ≤ 0 once the ETA has passed; None without an ETA
    eta: str | None  # "7:46 PM"
    pin: str | None
    attribution: str | None  # None when no map shows


def layout_delivery(c: DeliveryContent, measure: Measure) -> tuple[Op, ...]:
    ops: list[Op] = [_centred(c.clock, CLOCK, TEXT, measure)]
    if c.attribution:
        base = ATTRIBUTION_DOOR_BASE if c.phase == "at_door" else ATTRIBUTION.base
        ops.append(_right(c.attribution, Run(ATTRIBUTION.size, ATTRIBUTION.weight, base), TEXT2, ATTRIBUTION_RIGHT,
                          measure))
    ops += _door(c, measure) if c.phase == "at_door" else _hero(c, measure)
    ops += _stage_bar(STAGES.index(c.phase))
    return tuple(ops)


# ---- Preparing, On the way, Nearby ------------------------------------------------------------------

def _hero(c: DeliveryContent, measure: Measure) -> list[Op]:
    pin = c.pin if c.phase == "nearby" else None
    ops: list[Op] = []
    status_right = FRAME - MARGIN
    if pin:
        label = _right("PIN", STATUS, GOLD, FRAME - MARGIN, measure)
        ops += [label, _right(pin, HERO, GOLD, PIN_RIGHT, measure)]
        status_right = label.x - STATUS_PIN_GAP
    label = PHASE_LABELS[c.phase]
    if c.minutes is None:
        hero_right = (ops[1].x - STATUS_PIN_GAP) if pin else FRAME - MARGIN
        ops += _status(None, c.detail, status_right, measure)
        size = _first_fit(label, PROMOTED, BOLD, hero_right - MARGIN, measure)
        ops.append(Text(MARGIN, HERO.base, size, BOLD, GOLD, ellipsize(label, size, BOLD, hero_right - MARGIN, measure)))
        return ops
    ops += _status(label, c.detail, status_right, measure)
    if c.minutes > 0:
        digits = str(c.minutes)
        ops.append(Text(HERO_X, HERO.base, HERO.size, HERO.weight, TEXT, digits))
        unit_x = HERO_X + measure(digits, HERO.size, HERO.weight) + UNIT_GAP
        ops.append(Text(unit_x, UNIT.base, UNIT.size, UNIT.weight, TEXT, "min"))
        line = f"Arrives {c.eta}" if c.eta else None
    else:
        ops.append(Text(HERO_X, HERO.base, HERO.size, HERO.weight, TEXT, NOW_TEXT))
        line = f"Was due {c.eta}" if c.eta else None
    if line:
        ops.append(Text(MARGIN, ARRIVES.base, ARRIVES.size, ARRIVES.weight, TEXT2, line))
    return ops


def _status(label: str | None, detail: str | None, right: float, measure: Measure) -> list[Op]:
    """The status line: the phase in gold, then " · detail" in text2, ellipsized to `right`.
    Without a label (promoted to the hero) the detail starts at the margin, without the separator."""
    ops: list[Op] = []
    x = MARGIN
    if label:
        ops.append(Text(x, STATUS.base, STATUS.size, STATUS.weight, GOLD, label))
        x += measure(label, STATUS.size, STATUS.weight)
    if detail:
        s = f"{SEP}{detail}" if label else detail
        ops.append(Text(x, STATUS.base, STATUS.size, MEDIUM, TEXT2, ellipsize(s, STATUS.size, MEDIUM, right - x, measure)))
    return ops


# ---- At the door --------------------------------------------------------------------------------------

def _door(c: DeliveryContent, measure: Measure) -> list[Op]:
    width = FRAME - 2 * MARGIN
    if c.pin:
        ops: list[Op] = [_centred("PIN", DOOR_LABEL, GOLD, measure), _centred(c.pin, DOOR_PIN, TEXT, measure)]
        first, rest = HERE_TEXT, f"{SEP}{c.eta}" if c.eta else ""
    else:
        size = _first_fit(HERE_TEXT, DOOR_HERE, BOLD, width, measure)
        ops = [_centred(ellipsize(HERE_TEXT, size, BOLD, width, measure), Run(size, BOLD, DOOR_PIN.base), TEXT, measure)]
        if not c.eta:
            return ops
        first, rest = c.eta, ""
    w1 = measure(first, DOOR_LINE.size, DOOR_LINE.weight)
    w2 = measure(rest, DOOR_LINE.size, MEDIUM) if rest else 0.0
    x = CENTRE - (w1 + w2) / 2
    color = TEXT if c.pin else TEXT2
    ops.append(Text(x, DOOR_LINE.base, DOOR_LINE.size, DOOR_LINE.weight, color, first))
    if rest:
        ops.append(Text(x + w1, DOOR_LINE.base, DOOR_LINE.size, MEDIUM, TEXT2, rest))
    return ops


# ---- shared ---------------------------------------------------------------------------------------------

def _stage_bar(current: int) -> list[Op]:
    seg = (STAGE.w - 3 * STAGE.gap) / 4
    y = FRAME - STAGE.bottom - STAGE.h
    return [Rect(STAGE.x + i * (seg + STAGE.gap), y, seg, STAGE.h, STAGE.r, GOLD if i <= current else STAGE.track)
            for i in range(4)]


def _centred(s: str, run: Run, color: str, measure: Measure) -> Text:
    return Text(CENTRE - measure(s, run.size, run.weight) / 2, run.base, run.size, run.weight, color, s)


def _right(s: str, run: Run, color: str, right: float, measure: Measure) -> Text:
    return Text(right - measure(s, run.size, run.weight), run.base, run.size, run.weight, color, s)


def _first_fit(s: str, ladder: Sequence[float], weight: int, w: float, measure: Measure) -> float:
    return next((size for size in ladder if measure(s, size, weight) <= w), ladder[-1])
