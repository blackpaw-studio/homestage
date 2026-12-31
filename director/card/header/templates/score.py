"""The score template: a Team Tracker sensor as a mirrored scorebug, `[crest] 3 · ● P2 / 12:41 · 2 [crest]`, the away
team on the left and the home team on the right (the followed team on the left when that isn't known).

Each end of the island takes a wash of its team's colour. The scores are the largest thing in it (84 px, 700,
tabular). With the clock on the island has no room for abbreviations, so the crests carry the teams; with the clock
off `HAR` / `SUM` join them, the status sits on one line and the optional note shows below it in gold.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

from director.activities.logos import Logos
from director.activities.model import Activity, ScoreTemplate
from director.card.fonts import BOLD, SEMIBOLD
from director.card.header.glyphs import crest
from director.card.header.island import Content, Geometry, Wash
from director.card.header.pair import CompactTier, PairPrimary
from director.card.header.shapes import D, Logo, Prim, T
from director.card.header.templates.forms import COMPACT_KEYLINE_ALPHA
from director.card.header.templates.score_clock import period_clock
from director.card.header.tokens import (
    C_GAP, C_LEAD, C_SCORE_PX, C_SYMBOL, EDGE, FOOTNOTE, LABEL, LINE_GAP, P_EDGE, RED, SECONDARY,
)
from director.card.header.type import cap, ellipsize, measure, numeric, numeric_w
from director.card.layout import GOLD
from director.ha import EntityData

CREST = 64  # a crest's box; its shield spans 0.84 of it
CREST_W = 0.84 * CREST
SIDE_GAP = 16  # crest → what follows it
ABBR_GAP = 20  # abbreviation → score
SCORE_CLEAR = 20  # the least space between a score and the status block
LIVE_DOT, DOT_GAP, STATUS_SEP = 14, 10, 18
KEYLINE_ALPHA = 0.18
NEUTRAL = "#8e8e93"
MIN_LUMA = 0.12  # a team colour darker than this vanishes on the island's black
MAX_SCORE = 999
# The score's own numeral steps (a tad above the shared HERO); a three-digit score steps down until the row clears
# the status block.
HERO_STEPS = (84, 70, 60)
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


@dataclass(frozen=True)
class Team:
    abbr: str
    score: str
    colour: str
    logo: str | None


def _luma(colour: str) -> float:
    r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def team_colour(raw: object) -> str:
    """The first colour in Team Tracker's list that shows on black, else grey: a team colour that vanishes against
    the island (a crest in #000000) is worse than a neutral one."""
    items = raw if isinstance(raw, (list, tuple)) else ()
    usable = [c for c in items if isinstance(c, str) and _HEX.match(c)]
    return next((c for c in usable if _luma(c) >= MIN_LUMA), NEUTRAL)


def _score_text(raw: object) -> str:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return "–"
    try:
        return str(min(max(int(float(raw)), 0), MAX_SCORE))
    except ValueError:
        return "–"


def _text(raw: object, limit: int) -> str:
    return str(raw).strip()[:limit] if isinstance(raw, (str, int, float)) and not isinstance(raw, bool) else ""


def team(attrs: Mapping[str, Any], prefix: str) -> Team:
    logo = attrs.get(f"{prefix}_logo")
    return Team(_text(attrs.get(f"{prefix}_abbr"), 4).upper(), _score_text(attrs.get(f"{prefix}_score")),
                team_colour(attrs.get(f"{prefix}_colors")), logo if isinstance(logo, str) and logo else None)


def sides(attrs: Mapping[str, Any]) -> tuple[Team, Team]:
    """(away, home), left to right; the followed team (`team_*`) goes first unless it is known to be at home."""
    followed, opponent = team(attrs, "team"), team(attrs, "opponent")
    return (opponent, followed) if attrs.get("team_homeaway") == "home" else (followed, opponent)


def _mark(t: Team, cx: float, cy: float, logos: Logos, size: float = CREST) -> list[Prim]:
    """The team's logo when it has arrived (in the crest's footprint), else a crest in the team's colour."""
    logo = None if t.logo is None else logos.get(t.logo)
    return crest(cx, cy, size, t.colour) if logo is None else [Logo(cx, cy, 0.84 * size, t.logo, logo)]


def _side(t: Team, cx: float, cy: float, sign: int, show_abbr: bool, hero: float,
          logos: Logos) -> tuple[list[Prim], float]:
    """One team from its end-cap centre inwards: mark, abbreviation, score. Returns the prims and the inner edge."""
    out = _mark(t, cx, cy, logos)
    x = cx + sign * (CREST_W / 2 + SIDE_GAP)
    if show_abbr:
        out.append(T(x, cy + cap(FOOTNOTE) / 2, FOOTNOTE, SEMIBOLD, SECONDARY, t.abbr, "ls" if sign > 0 else "rs"))
        x += sign * (measure(t.abbr, FOOTNOTE, SEMIBOLD) + ABBR_GAP)
    out += _digits(x, cy + cap(hero) / 2, hero, BOLD, LABEL, t.score, "l" if sign > 0 else "r")
    return out, x + sign * numeric_w(t.score, hero, BOLD)


def _digits(x: float, base: float, px: float, weight: int, colour: str, s: str, anchor: str) -> list[Prim]:
    """Tabular numerals as per-glyph text, each digit centred in a cell as wide as the widest digit."""
    return [T(g.x, g.base, g.px, g.weight, colour, g.char, "ms") for g in numeric(x, base, px, weight, s, anchor)]


@dataclass(frozen=True)
class Status:
    period: str
    clock: str
    live: bool


def _status(s: Status, mid: float, cy: float, wide: bool, note: str) -> tuple[list[Prim], float]:
    """`● P2` over the game clock; wide (clock off): `● P2  12:41` over the note in gold. Centred on `mid`."""
    px = FOOTNOTE
    period_w = measure(s.period, px, SEMIBOLD)
    dot_w = LIVE_DOT + DOT_GAP if s.live else 0
    w1 = dot_w + period_w + (STATUS_SEP + numeric_w(s.clock, px, SEMIBOLD) if wide and s.clock else 0)
    below = bool(note) if wide else bool(s.clock)
    block = cap(px) * 2 + LINE_GAP if below else cap(px)
    b1 = cy - block / 2 + cap(px)
    x = mid - w1 / 2
    out: list[Prim] = [D(x + LIVE_DOT / 2, b1 - cap(px) / 2, LIVE_DOT, RED)] if s.live else []
    out.append(T(x + dot_w, b1, px, SEMIBOLD, LABEL, s.period))
    if wide and s.clock:
        out += _digits(x + dot_w + period_w + STATUS_SEP, b1, px, SEMIBOLD, SECONDARY, s.clock, "l")
    if not below:
        return out, w1
    b2 = b1 + LINE_GAP + cap(px)
    if wide:
        out.append(T(mid, b2, px, SEMIBOLD, GOLD, note, "ms"))
        return out, max(w1, measure(note, px, SEMIBOLD))
    out += _digits(mid, b2, px, SEMIBOLD, SECONDARY, s.clock, "m")  # tabular: it doesn't jitter as it counts down
    return out, max(w1, numeric_w(s.clock, px, SEMIBOLD))


def _status_of(entity: EntityData, with_clock: bool) -> Status:
    """`● P2` over the clock while live; `FINAL` alone once the game is over (the clock line has nothing to say)."""
    label, clock = period_clock(entity)
    return Status(label, clock if with_clock else "", entity.state == "IN")


def _note(template: ScoreTemplate, attrs: Mapping[str, Any]) -> str:
    return "" if template.note_attribute is None else _text(attrs.get(template.note_attribute), 80)


def content(activity: Activity, entity: EntityData, geo: Geometry, now: datetime, tz: tzinfo, logos: Logos) -> Content:
    template = activity.template
    assert isinstance(template, ScoreTemplate)
    attrs = entity.attributes
    away, home = sides(attrs)
    wide = not geo.beside_clock
    status = _status_of(entity, True)
    cy, mid = geo.cy, (geo.x0 + geo.x1) / 2
    note = _note(template, attrs)
    block, sw = _status(status, mid, cy, wide, "")
    fits = ((hero, abbr) for hero in HERO_STEPS for abbr in ((True, False) if wide else (False,)))
    for hero, show_abbr in fits:  # abbreviations go first when the row is tight, then the numerals shrink
        left, lx = _side(away, geo.x0 + EDGE + CREST_W / 2, cy, 1, show_abbr, hero, logos)
        right, rx = _side(home, geo.x1 - EDGE - CREST_W / 2, cy, -1, show_abbr, hero, logos)
        if mid - sw / 2 - lx >= SCORE_CLEAR and rx - (mid + sw / 2) >= SCORE_CLEAR:
            break
    if wide and note:  # the note takes only the room between the scores
        room = 2 * (min(mid - lx, rx - mid) - SCORE_CLEAR)
        block, _ = _status(status, mid, cy, wide, ellipsize(note, FOOTNOTE, SEMIBOLD, room))
    washes = (Wash(away.colour, "left"), Wash(home.colour, "right"))
    return Content((*left, *right, *block), LABEL, KEYLINE_ALPHA, washes)


# ---- two at once -------------------------------------------------------------------------------------------------

PAIR_HERO = HERO_STEPS[-1]  # the pair's numerals: the scorebug's smallest step
COMPACT_WASH_REACH = 0.55  # a compact is short: each team's wash reaches further in


def pair(activity: Activity, entity: EntityData, now: datetime, tz: tzinfo, logos: Logos) -> PairPrimary:
    """The scorebug at its smallest numerals. Essentials: the crests, the scores and the live dot; the period
    (`● P2`) shows only from what the row has to spare, and the game clock never does."""
    assert isinstance(activity.template, ScoreTemplate)
    away, home = sides(entity.attributes)
    status = _status_of(entity, False)
    side = CREST_W + SIDE_GAP + max(numeric_w(t.score, PAIR_HERO, BOLD) for t in (away, home))
    need = 2 * (P_EDGE + side + SCORE_CLEAR) + LIVE_DOT

    def draw(geo: Geometry) -> Content:
        cy, mid = geo.cy, (geo.x0 + geo.x1) / 2
        left, lx = _side(away, geo.x0 + P_EDGE + CREST_W / 2, cy, 1, False, PAIR_HERO, logos)
        right, rx = _side(home, geo.x1 - P_EDGE - CREST_W / 2, cy, -1, False, PAIR_HERO, logos)
        block, sw = _status(status, mid, cy, False, "")
        if mid - sw / 2 - lx < SCORE_CLEAR or rx - (mid + sw / 2) < SCORE_CLEAR:
            block = [D(mid, cy, LIVE_DOT, RED)] if status.live else []
        washes = (Wash(away.colour, "left"), Wash(home.colour, "right"))
        return Content((*left, *right, *block), LABEL, KEYLINE_ALPHA, washes)

    with_period = need - LIVE_DOT + _status(status, 0, 0, False, "")[1]
    return PairPrimary(need, need, draw, ((with_period, with_period),))


def _compact_tier(away: Team, home: Team, crests: bool, logos: Logos) -> CompactTier:
    """`crest 3 – 2 crest` (each crest concentric in its end cap), or `3 – 2` alone; each end washed in its team's
    colour."""
    px, mark_w = C_SCORE_PX, 0.84 * C_SYMBOL
    sw = numeric_w(away.score, px, BOLD) + measure(" – ", px, BOLD) + numeric_w(home.score, px, BOLD)
    side = mark_w + C_GAP if crests else 0
    w = 2 * (C_LEAD + side) + sw

    def draw(geo: Geometry) -> Content:
        cy = geo.cy
        prims: list[Prim] = []
        if crests:
            prims += _mark(away, geo.x0 + C_LEAD + mark_w / 2, cy, logos, C_SYMBOL)
            prims += _mark(home, geo.x1 - C_LEAD - mark_w / 2, cy, logos, C_SYMBOL)
        x, base = geo.x0 + (geo.w - sw) / 2, cy + cap(px) / 2
        prims += _digits(x, base, px, BOLD, LABEL, away.score, "l")
        x += numeric_w(away.score, px, BOLD)
        prims.append(T(x, base, px, BOLD, SECONDARY, " – "))
        x += measure(" – ", px, BOLD)
        prims += _digits(x, base, px, BOLD, LABEL, home.score, "l")
        washes = (Wash(away.colour, "left", reach=COMPACT_WASH_REACH),
                  Wash(home.colour, "right", reach=COMPACT_WASH_REACH))
        return Content(tuple(prims), RED, COMPACT_KEYLINE_ALPHA, washes)

    return CompactTier(w, True, draw)


def compact(activity: Activity, entity: EntityData, _now: datetime, _tz: tzinfo,
            logos: Logos) -> tuple[CompactTier, ...]:
    """crest–score–crest, then the score alone: a score has no glyph-only form."""
    assert isinstance(activity.template, ScoreTemplate)
    away, home = sides(entity.attributes)
    return _compact_tier(away, home, True, logos), _compact_tier(away, home, False, logos)
