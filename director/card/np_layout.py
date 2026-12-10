"""The Now Playing card's layout, v3.

Pure: `NpMedia` or `NpIdle` in, draw ops out, in output px on the 1088 frame (the renderer scales
by size / 1088 at paint time). The v3 mockup (docs/design/np-v3/mock.py) is normative: its
constants, fitting and positions, rounded with Python's round() as it does. It shares the
delivery card's clock run, stage-bar geometry and colours.

TV puts the series in the hero and `S2 · E5  Episode` in the detail line, so the hero never
changes as metadata arrives; film shows its title alone; music keeps v2's title over
artist · album. Live and idle keep v2's type scale.

The ops come in two lists: `static` (wash, scrims, artwork, text block, clock) changes with the
item and the minute, and `moving` (the bar and times, or Live / Paused) changes every second, so
the renderer can cache the static layer and redraw only the bottom band while something plays.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from director.card.delivery_layout import CLOCK, FRAME, MARGIN, STAGE, Run
from director.card.layout import BG, GOLD, LINE, TEXT, TEXT2, Dot, Rect, Text
from director.card.layout import BASE as BASELINE
from director.card.np_crop import PORTRAIT_CROP_BIAS
from director.now_playing_state import NpState

Measure = Callable[[str, float, int], float]  # (text, px, weight) -> advance width, output px
Cap = Callable[[float, int], int]  # (px, weight) -> cap height, output px

W = FRAME - 2 * MARGIN  # 960
MEDIUM, SEMIBOLD, BOLD = 500, 600, 700
WHITE = "#ffffff"
TRACK_ALPHA = 0.16
PAUSED_ALPHA = 0.42
ELLIPSIS = "…"
MINUS = "−"
APP_FALLBACK = "Apple TV"

BAR_Y = 956  # the delivery stage bar's x, width, height and radius, raised for the times under it
TIMES = Run(48, SEMIBOLD, 1032)  # 56 above the bottom edge
DETAIL = (56, 50, 44)  # the detail line's ladder with art
DETAIL_BASE = BAR_Y - 56  # 900: with art, the last text line always sits here
HERO_ONE = (136, 120, 104)
HERO_TWO = (104, 92)
HERO_LEAD = 1.08
GAP_HERO_DETAIL = 40  # hero baseline to detail cap top
SEP = "  "  # between S2 · E5 and the episode title
APP_ICON, APP_NAME, APP_ICON_GAP = 52, 44, 18  # with art: icon side, name px, icon to name
GAP_APP_HERO = 36  # app row bottom to hero cap top


@dataclass(frozen=True)
class ArtSpec:
    top: int = 176  # the square tile's top, under the 84 px clock
    gap_to_text: int = 48
    radius: int = 24
    bleed_h: int = 660  # landscape art across the top
    fade: int = 240
    fade_gap: int = 24
    poster_fade: int = 340  # and its foot, ending just under the hero's cap top


ART = ArtSpec()
WASH_MIX = 0.4
SCRIM_ALPHA, SCRIM_RAMP = 0.6, 200
TOP_SCRIM = (0, 200, 0.72, 0.0)  # keeps the clock legible over a bleed
WIDE_MIN, PORTRAIT_MAX = 1.3, 0.9  # aspect: at least WIDE_MIN bleeds across the top, under PORTRAIT_MAX fills the frame


@dataclass(frozen=True)
class NoArtSpec:
    icon: int = 136
    name_px: int = 56
    icon_gap: int = 32  # icon to name
    gap_to_hero: int = 64  # icon bottom to hero cap top
    one: tuple[int, ...] = (152, 136, 120)
    two: tuple[int, ...] = (120, 108, 96)
    detail: tuple[int, ...] = (64, 56, 48)
    clock_gap: int = 40  # the block is centred between the clock baseline + this and the detail baseline


NOART = NoArtSpec()
PAUSE_W, PAUSE_GAP, PAUSE_R, PAUSE_AFTER = 11, 10, 3, 18
LIVE_DOT = 20  # v1's 22-unit dot, at v2's times scale
IDLE_CLOCK = (322, 282, 242)  # v1's 640 → 560 → 480 units, at 1088
IDLE_GAP = 24  # v1's 48 units
VIDEO = frozenset({"video", "tv"})


# ---- ops beyond the shared Text, Rect and Dot -----------------------------------------------------

@dataclass(frozen=True)
class Wash:
    """The artwork's colour over the whole frame: blurred to 24 px, blended toward `tint` by 1 − mix."""
    tint: str
    mix: float


@dataclass(frozen=True)
class Scrim:
    """`color` at alpha a0 above y0, linear to a1 at y1, a1 below."""
    y0: float
    y1: float
    a0: float
    a1: float
    color: str = BG


@dataclass(frozen=True)
class Shadow:
    dy: float
    blur: float
    alpha: float


ART_SHADOW = Shadow(16, 28, 0.5)


@dataclass(frozen=True)
class Art:
    """The artwork, cover-fitted to the box; `fade` (y0, y1) fades it out downwards."""
    x: float
    y: float
    w: float
    h: float
    r: float
    fade: tuple[float, float] | None
    shadow: Shadow | None


@dataclass(frozen=True)
class Bleed:
    """Portrait art cover-fitted to the box, `crop_top` of its vertical overflow cropped from the top;
    it fades out downwards over `fade` (y0, y1), into the wash of its own colour."""
    x: float
    y: float
    w: float
    h: float
    crop_top: float
    fade: tuple[float, float]


@dataclass(frozen=True)
class Icon:
    """The app's real icon in a rounded square, with a hairline. Emitted only when the app has one."""
    x: float
    y: float
    side: float


@dataclass(frozen=True)
class Glow:
    """No artwork: `color` as a soft radial light from behind the icon (np_icon.paint_glow)."""
    color: str


@dataclass(frozen=True)
class Halo:
    """A soft dark copy of `text`'s glyphs (Gaussian `blur`, opacity `alpha`), painted under the text itself."""
    text: Text
    blur: float
    alpha: float


CLOCK_HALO = (14.0, 0.9)  # blur (frame units) and opacity: lifts the clock off bright art without dimming the rest
NEUTRAL_GLOW = "#3d3d3d"  # a grey icon's glow (np_icon.glow_color)
NpOp = Text | Rect | Dot | Wash | Scrim | Art | Bleed | Icon | Glow | Halo


# ---- content ----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ArtInfo:
    w: int
    h: int
    tint: str  # make_art.py tint(): the mean colour at lightness 0.14, saturation ≤ 0.45


@dataclass(frozen=True)
class IconInfo:
    """Present only when the app has a real icon; its absence draws no icon and no tinted glow."""
    glow: str  # the no-art glow's colour, taken from the icon shown (np_icon.glow_color)


@dataclass(frozen=True)
class NpMedia:
    now: str  # "9:14"
    app: str
    paused: bool = False
    title: str | None = None
    series: str | None = None
    season: int | None = None
    episode: int | None = None
    artist: str | None = None
    album: str | None = None
    position: float = 0.0  # seconds
    duration: float | None = None  # seconds; None: live
    art: ArtInfo | None = None
    app_id: str | None = None
    media_type: str | None = None  # "music", "video", "tv" or None
    icon: IconInfo | None = None


@dataclass(frozen=True)
class NpIdle:
    """Nothing to show: the card is a clock face with one quiet line."""
    now: str
    line: str


NpContent = NpMedia | NpIdle


@dataclass(frozen=True)
class NpOps:
    static: tuple[NpOp, ...]
    moving: tuple[NpOp, ...]


SHOWN = {"playing": False, "seeking": False, "loading": False, "paused": True}  # play state -> paused


def idle_line(state: NpState, device: str) -> str:
    if state.status == "needs_repair":
        return f"{device} needs re-pair"
    if state.status == "connecting":
        return f"Waiting for {device}"
    return f"Nothing playing on {device}"


def content_for(state: NpState, now: datetime, clock: str, device: str, art: ArtInfo | None,
                icon: IconInfo | None = None) -> NpContent:
    """What the card shows for one Apple TV at `now`. Seeking and loading keep the item on screen."""
    paused = SHOWN.get(state.play_state)
    if state.status != "connected" or paused is None:
        return NpIdle(now=clock, line=idle_line(state, device))
    duration = state.duration if state.duration is not None and state.duration > 0 else None
    position = state.position or 0.0
    if state.play_state == "playing" and state.updated_at is not None:
        position += max(0.0, (now - state.updated_at).total_seconds())
    if duration is not None:
        position = min(position, duration)
    return NpMedia(now=clock, app=state.app_name or APP_FALLBACK, paused=paused, title=state.title,
                   series=state.series, season=state.season, episode=state.episode, artist=state.artist,
                   album=state.album, position=max(0.0, position), duration=duration, art=art,
                   app_id=state.app_id, media_type=state.media_type, icon=icon)


# ---- fitting (v2 layout.py) -----------------------------------------------------------------------

def ellipsize(s: str, px: float, weight: int, w: float, measure: Measure) -> str:
    """Drop whole words first (and the punctuation they leave), then characters."""
    if measure(s, px, weight) <= w:
        return s
    words = s.split(" ")
    while len(words) > 1:
        words = words[:-1]
        cand = " ".join(words).rstrip(",:;·-") + ELLIPSIS
        if measure(cand, px, weight) <= w:
            return cand
    chars = s
    while chars and measure(chars + ELLIPSIS, px, weight) > w:
        chars = chars[:-1]
    return chars + ELLIPSIS


def wrap2(s: str, px: float, weight: int, w: float, measure: Measure) -> tuple[str, str]:
    words = s.split(" ")
    i = 0
    while i < len(words) and measure(" ".join(words[: i + 1]), px, weight) <= w:
        i += 1
    i = max(i, 1)
    return " ".join(words[:i]), " ".join(words[i:])


def fit_title(s: str, one: tuple[int, ...], two: tuple[int, ...], measure: Measure) -> tuple[int, list[str]]:
    for px in one:
        if measure(s, px, BOLD) <= W:
            return px, [s]
    for px in two:
        a, b = wrap2(s, px, BOLD, W, measure)
        if b and measure(b, px, BOLD) <= W and measure(a, px, BOLD) <= W:
            return px, [a, b]
    px = two[-1]
    a, b = wrap2(s, px, BOLD, W, measure)
    # a first word wider than the frame is cut too (v2 leaves it whole)
    return px, [ellipsize(a, px, BOLD, W, measure), ellipsize(b, px, BOLD, W, measure)] if b else \
        [ellipsize(a, px, BOLD, W, measure)]


Run = tuple[str, str]  # (text, colour)


def hero_and_detail(np: NpMedia) -> tuple[str, list[Run]]:
    """TV: the series is the hero and the episode the detail, so the hero never changes as metadata
    arrives. Film: the title alone. Music and the rest: v2's title over artist · album."""
    if np.series:
        s, e = np.season, np.episode
        se = (f"S{s} · E{e}" if s is not None and e is not None else f"Season {s}" if s is not None
              else f"E{e}" if e is not None else "")
        ep = np.title if np.title and np.title != np.series else ""
        if se and ep:
            return np.series, [(se, TEXT2), (SEP, TEXT2), (ep, TEXT)]
        if se:
            return np.series, [(f"Season {s} · Episode {e}" if s is not None and e is not None else se, TEXT2)]
        return np.series, [(ep, TEXT)] if ep else []
    hero = np.title or np.app
    if np.media_type in VIDEO:
        return hero, []
    parts = [p for p in (np.artist, np.album) if p]
    return hero, [(" · ".join(parts), TEXT2)] if parts else []


def fit_detail(runs: list[Run], ladder: tuple[int, ...], measure: Measure) -> tuple[int, list[Run]]:
    """The largest size that fits; at the smallest, only the last run (the episode title) is cut."""
    def total(px: int) -> float:
        return sum(measure(t, px, SEMIBOLD) for t, _ in runs)

    for px in ladder:
        if total(px) <= W:
            return px, runs
    px = ladder[-1]
    head = sum(measure(t, px, SEMIBOLD) for t, _ in runs[:-1])
    last, color = runs[-1]
    return px, [*runs[:-1], (ellipsize(last, px, SEMIBOLD, W - head, measure), color)]


def clock_str(sec: float, dur: float) -> str:
    sec = max(0, int(sec))
    h, m, s = sec // 3600, sec // 60 % 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if dur >= 3600 else f"{sec // 60}:{s:02d}"


# ---- ops ----------------------------------------------------------------------------------------

def text(s: str, px: float, weight: int, color: str, x: float, base: float, align: str = "left") -> Text:
    return Text(round(x), round(base), px, weight, color, s, align)  # type: ignore[arg-type]


def rect(x: float, y: float, w: float, h: float, r: float, fill: str, alpha: float = 1.0) -> Rect:
    return Rect(round(x), round(y), round(w), round(h), r, fill, alpha)


def clock_op(np: NpMedia) -> Text:
    return text(np.now, CLOCK.size, CLOCK.weight, TEXT, FRAME / 2, CLOCK.base, "center")


def pause_glyph(base: float, cap: Cap) -> list[NpOp]:
    ch = cap(TIMES.size, TIMES.weight)
    return [rect(MARGIN, base - ch, PAUSE_W, ch, PAUSE_R, TEXT),
            rect(MARGIN + PAUSE_W + PAUSE_GAP, base - ch, PAUSE_W, ch, PAUSE_R, TEXT)]


def live_ops(np: NpMedia, cap: Cap) -> list[NpOp]:
    """No duration: no bar, and the elapsed slot says Live (or Paused, with no time)."""
    px, wt, base = TIMES
    if np.paused:
        return [*pause_glyph(base, cap), text("Paused", px, wt, TEXT, MARGIN + 2 * PAUSE_W + PAUSE_GAP + PAUSE_AFTER,
                                              base)]
    y = base - cap(px, wt) / 2 - LIVE_DOT / 2
    return [Dot(MARGIN, y, LIVE_DOT, GOLD), text("Live", px, wt, GOLD, MARGIN + LIVE_DOT + PAUSE_AFTER, base)]


def progress_ops(np: NpMedia, measure: Measure, cap: Cap) -> list[NpOp]:
    if np.duration is None:
        return live_ops(np, cap)
    f = max(0.0, min(1.0, np.position / np.duration))
    fill_w = max(STAGE.h, W * f) if np.position > 0 else 0
    ops: list[NpOp] = [rect(STAGE.x, BAR_Y, STAGE.w, STAGE.h, STAGE.h / 2, WHITE, TRACK_ALPHA)]
    if fill_w:
        fill, alpha = (WHITE, PAUSED_ALPHA) if np.paused else (GOLD, 1.0)
        ops.append(rect(STAGE.x, BAR_Y, fill_w, STAGE.h, STAGE.h / 2, fill, alpha))
    px, wt, base = TIMES
    elapsed = clock_str(np.position, np.duration)
    ops.append(text(MINUS + clock_str(np.duration - np.position, np.duration), px, wt, TEXT2, FRAME - MARGIN, base,
                    "right"))
    if not np.paused:
        return [*ops, text(elapsed, px, wt, TEXT, MARGIN, base)]
    x = MARGIN + 2 * PAUSE_W + PAUSE_GAP + PAUSE_AFTER
    return [*ops, *pause_glyph(base, cap), text("Paused", px, wt, TEXT, x, base),
            text(f" · {elapsed}", px, MEDIUM, TEXT2, x + measure("Paused", px, wt), base)]


def detail_ops(runs: list[Run], px: int, x: float, base: float, measure: Measure) -> list[NpOp]:
    ops: list[NpOp] = []
    for t, color in runs:
        ops.append(text(t, px, SEMIBOLD, color, x, base))
        x += measure(t, px, SEMIBOLD)
    return ops


def app_row(np: NpMedia, x: float, bottom: float, side: float, name_px: float, gap: float, max_w: float,
            measure: Measure, cap: Cap) -> list[NpOp]:
    """The icon (when the app has one) with its bottom on `bottom`, the name in text2 centred on the row.
    With no icon the name stands alone from `x`, on the same baseline, so the block does not move."""
    has_icon = np.icon is not None
    nx = x + side + gap if has_icon else x
    name = ellipsize(np.app, name_px, SEMIBOLD, max_w - (nx - x), measure)
    label = text(name, name_px, SEMIBOLD, TEXT2, nx, bottom - side / 2 + cap(name_px, SEMIBOLD) / 2)
    return [Icon(x, bottom - side, side), label] if has_icon else [label]


def text_block(np: NpMedia, measure: Measure, cap: Cap) -> tuple[list[NpOp], float, float]:
    """Bottom-anchored: the detail on a fixed baseline, the hero and app line stacked above it.
    Returns the ops, the hero's cap top and the block's top."""
    ops: list[NpOp] = []
    hero, detail = hero_and_detail(np)
    base = DETAIL_BASE
    if detail:
        dpx, runs = fit_detail(detail, DETAIL, measure)
        ops += detail_ops(runs, dpx, MARGIN, base, measure)
        base -= cap(dpx, SEMIBOLD) + GAP_HERO_DETAIL
    hpx, lines = fit_title(hero, HERO_ONE, HERO_TWO, measure)
    lead = round(hpx * HERO_LEAD)
    ops += [text(line, hpx, BOLD, TEXT, MARGIN, base - i * lead) for i, line in enumerate(reversed(lines))]
    hero_top = base - (len(lines) - 1) * lead - cap(hpx, BOLD)
    app_bottom = hero_top - GAP_APP_HERO
    ops += app_row(np, MARGIN, app_bottom, APP_ICON, APP_NAME, APP_ICON_GAP, W, measure, cap)
    return ops, hero_top, app_bottom - APP_ICON


def bleeds_under_clock(art: ArtInfo) -> bool:
    aspect = art.w / art.h
    return aspect >= WIDE_MIN or aspect < PORTRAIT_MAX


def art_ops(art: ArtInfo, text_top: float) -> list[NpOp]:
    aspect = art.w / art.h
    wash = Wash(art.tint, WASH_MIX)
    scrim = Scrim(text_top - SCRIM_RAMP, text_top, 0.0, SCRIM_ALPHA)  # under the artwork, never on it
    if aspect >= WIDE_MIN:
        fade_end = min(text_top - ART.fade_gap, ART.bleed_h)
        bleed = Art(0, 0, FRAME, ART.bleed_h, 0, (fade_end - ART.fade, fade_end), None)
        return [wash, scrim, bleed, Scrim(*TOP_SCRIM)]
    if aspect < PORTRAIT_MAX:
        fade_end = min(FRAME, text_top - ART.fade_gap)
        poster = Bleed(0, 0, FRAME, FRAME, PORTRAIT_CROP_BIAS, (fade_end - ART.poster_fade, fade_end))
        return [wash, scrim, poster, Scrim(*TOP_SCRIM)]
    box_h = text_top - ART.gap_to_text - ART.top
    h = box_h if aspect <= W / box_h else W / aspect
    w = h * aspect
    return [wash, scrim, Art((FRAME - w) / 2, ART.top, w, h, ART.radius, None, ART_SHADOW)]


def noart_ops(np: NpMedia, measure: Measure, cap: Cap) -> list[NpOp]:
    """The icon's glow (neutral without an icon), then the app row, hero and detail as one block centred under the clock."""
    n = NOART
    hero, detail = hero_and_detail(np)
    hpx, lines = fit_title(hero, n.one, n.two, measure)
    lead = round(hpx * HERO_LEAD)
    dpx, runs = fit_detail(detail, n.detail, measure) if detail else (0, [])
    hero_h = cap(hpx, BOLD) + (len(lines) - 1) * lead
    block = n.icon + n.gap_to_hero + hero_h + (GAP_HERO_DETAIL + cap(dpx, SEMIBOLD) if detail else 0)
    top_limit = CLOCK.base + n.clock_gap
    top = top_limit + (DETAIL_BASE - top_limit - block) / 2
    ops: list[NpOp] = [Glow(np.icon.glow if np.icon is not None else NEUTRAL_GLOW),
                       *app_row(np, MARGIN, top + n.icon, n.icon, n.name_px, n.icon_gap, W, measure, cap)]
    base = top + n.icon + n.gap_to_hero + cap(hpx, BOLD)
    ops += [text(line, hpx, BOLD, TEXT, MARGIN, base + i * lead) for i, line in enumerate(lines)]
    if detail:
        ops += detail_ops(runs, dpx, MARGIN, base + (len(lines) - 1) * lead + GAP_HERO_DETAIL + cap(dpx, SEMIBOLD),
                          measure)
    return ops


def idle_ops(np: NpIdle, measure: Measure) -> list[NpOp]:
    """v1's clock face at v2's scale: the time centred and large, the quiet line under it."""
    size = next((z for z in IDLE_CLOCK if measure(np.now, z, BOLD) <= W), IDLE_CLOCK[-1])
    ls = next((z for z in DETAIL if measure(np.line, z, SEMIBOLD) <= W), DETAIL[-1])
    top = (FRAME - (size * LINE + IDLE_GAP + ls * LINE)) / 2
    return [text(np.now, size, BOLD, TEXT, FRAME / 2, top + size * BASELINE, "center"),
            text(ellipsize(np.line, ls, SEMIBOLD, W, measure), ls, SEMIBOLD, TEXT2, FRAME / 2,
                 top + size * LINE + IDLE_GAP + ls * BASELINE, "center")]


def layout_now_playing(np: NpContent, measure: Measure, cap: Cap) -> NpOps:
    if isinstance(np, NpIdle):
        return NpOps(tuple(idle_ops(np, measure)), ())
    moving = tuple(progress_ops(np, measure, cap))
    if np.art is None:
        return NpOps((*noart_ops(np, measure, cap), clock_op(np)), moving)
    block, _, text_top = text_block(np, measure, cap)
    clock = clock_op(np)
    under = (Halo(clock, *CLOCK_HALO),) if bleeds_under_clock(np.art) else ()  # art under the clock needs a lift
    return NpOps((*art_ops(np.art, text_top), *block, *under, clock), moving)
