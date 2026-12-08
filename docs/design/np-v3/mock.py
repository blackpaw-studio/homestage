"""Now Playing card v3: design mockups. Not production code.

Renders the v3 proposal at 1088 × 1088 using the project's painters (fonts, text/rect ops, row masks,
artwork cover-fit and tint), next to the current v2 renderer's output for the same inputs. All artwork
and app icons are synthetic placeholders drawn here, so no real brand icon is reproduced.

    uv run --frozen python docs/design/np-v3/mock.py OUT_DIR

writes v3-<state>.png, v2-<state>.png and contact.png into OUT_DIR.
"""

from __future__ import annotations

import colorsys
import hashlib
import io
import math
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from director.card import delivery_layout  # noqa: E402
from director.card.delivery_layout import Run  # noqa: E402
from director.card.delivery_render import row_mask  # noqa: E402
from director.card.fonts import load_font  # noqa: E402
from director.card.layout import BG, GOLD, TEXT, TEXT2, Rect, Text, js_round  # noqa: E402
from director.card.np_layout import ellipsize as np_ellipsize  # noqa: E402
from director.card.np_render import NowPlayingRenderer, cover, metrics, tint  # noqa: E402
from director.card.render import _rgb, paint_op, rounded_mask  # noqa: E402
from director.now_playing import decode_artwork  # noqa: E402
from director.now_playing_state import NpState  # noqa: E402

# ---- v3 spec (frame px on the 1088 frame) ------------------------------------------------------------

FRAME, MARGIN, SS = 1088, 64, 2
W = FRAME - 2 * MARGIN
MEDIUM, SEMIBOLD, BOLD = 500, 600, 700

CLOCK = Run(84, SEMIBOLD, 121)  # v2: 64 @ 107. Cap top stays at ~60 px, the same air as the bar's 56.

BAR_Y, BAR_H, TIMES = 956, 12, Run(48, SEMIBOLD, 1032)  # unchanged from v2
DETAIL_BASE = 900  # v2's SUB_BASE: the last text line always sits here when art shows

APP_ICON, APP_NAME, APP_GAP = 52, 44, 18  # app row: icon, name px (v2 44), icon→name
ICON_R = 0.2237  # Apple's icon corner, as a share of the side
HERO_ONE, HERO_TWO, HERO_LEAD = (136, 120, 104), (104, 92), 1.08  # v2, kept
DETAIL = (56, 50, 44)  # v2 subtitle ladder (56,50,44), kept
GAP_APP_HERO, GAP_HERO_DETAIL = 36, 40  # app-row bottom → hero cap top; hero baseline → detail cap top (v2 44 / 40)

ART_TOP, ART_GAP, ART_R = 176, 48, 24
POSTER_APP_GAP = 40  # poster → app row beside it
BLEED_H, BLEED_FADE, WIDE_MIN = 660, 240, 1.3  # any landscape art ≥ 1.3:1 bleeds (v2: 16:9 ± 2 % only)
POSTER_H, POSTER_SIDE_FADE, POSTER_FADE = 1000, 300, 340  # portrait art bleeds in from the right edge, fading left and down
WASH_MIX, SCRIM_ALPHA, SCRIM_RAMP = 0.4, 0.6, 200
TOP_SCRIM = (0, 200, 0.72, 0.0)

NOART_ICON, NOART_NAME, NOART_GAP = 136, 56, 32
NOART_ONE, NOART_TWO = (152, 136, 120), (120, 108, 96)  # v2: (168,148,128) / (128,112)
NOART_DETAIL = (64, 56, 48)  # v2 noart subtitle ladder, kept
NOART_GAP_HERO = 64
GLOW = dict(lightness=0.24, saturation=0.5, cx=0.18, cy=0.30, radius=1.05, alpha=0.95)

MONO_HUES = ("#5e5ce6", "#0a84ff", "#30b0c7", "#30d158", "#ff9f0a", "#ff6b4a", "#ff375f", "#bf5af2")

measure, cap = metrics(SS)


# ---- content ------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Item:
    app: str
    bundle: str
    icon: Image.Image | None
    title: str | None  # what MediaRemote calls the title
    series: str | None = None
    season: int | None = None
    episode: int | None = None
    artist: str | None = None
    album: str | None = None
    position: float = 0
    duration: float | None = None
    art: Image.Image | None = None
    now: str = "9:14"


def hero_and_detail(it: Item) -> tuple[str, list[tuple[str, str]]]:
    """TV: the series is the hero and the episode the detail, so the hero never changes as metadata
    arrives. Music and film: v2's title over artist · album."""
    if it.series:
        se = f"S{it.season} · E{it.episode}" if it.season and it.episode else \
            f"Season {it.season}" if it.season else ""
        ep = it.title if it.title and it.title != it.series else ""
        if se and ep:
            return it.series, [(se, TEXT2), ("  ", TEXT2), (ep, TEXT)]
        if se:
            spelled = f"Season {it.season} · Episode {it.episode}" if it.episode else se
            return it.series, [(spelled, TEXT2)]
        return it.series, [(ep, TEXT)] if ep else []
    parts = [p for p in (it.artist, it.album) if p]
    return it.title or it.app, [(" · ".join(parts), TEXT2)] if parts else []


# ---- fitting ------------------------------------------------------------------------------------------

def fit_hero(s: str, one: Sequence[int], two: Sequence[int]) -> tuple[int, list[str]]:
    for px in one:
        if measure(s, px, BOLD) <= W:
            return px, [s]
    for px in two:
        a, b = wrap2(s, px)
        if b and measure(a, px, BOLD) <= W and measure(b, px, BOLD) <= W:
            return px, [a, b]
    px = two[-1]
    a, b = wrap2(s, px)
    return px, [np_ellipsize(a, px, BOLD, W, measure), np_ellipsize(b, px, BOLD, W, measure)]


def wrap2(s: str, px: int) -> tuple[str, str]:
    words, i = s.split(" "), 0
    while i < len(words) and measure(" ".join(words[: i + 1]), px, BOLD) <= W:
        i += 1
    i = max(i, 1)
    return " ".join(words[:i]), " ".join(words[i:])


def fit_detail(runs: list[tuple[str, str]], ladder: Sequence[int]) -> tuple[int, list[tuple[str, str]]]:
    """Largest size that fits; at the smallest, only the last run (the episode title) is cut."""
    total = lambda px: sum(measure(s, px, SEMIBOLD) for s, _ in runs)  # noqa: E731
    for px in ladder:
        if total(px) <= W:
            return px, runs
    px = ladder[-1]
    head = sum(measure(s, px, SEMIBOLD) for s, _ in runs[:-1])
    last, color = runs[-1]
    return px, [*runs[:-1], (np_ellipsize(last, px, SEMIBOLD, W - head, measure), color)]


# ---- synthetic assets ----------------------------------------------------------------------------------

def vgrad(size: tuple[int, int], top: str, bottom: str) -> Image.Image:
    a, b = _rgb(top), _rgb(bottom)
    col = Image.new("RGB", (1, 256))
    col.putdata([tuple(round(a[c] + (b[c] - a[c]) * y / 255) for c in range(3)) for y in range(256)])
    return col.resize(size, Image.BICUBIC)


def placeholder_icon(top: str, bottom: str, glyph: Callable[[ImageDraw.ImageDraw, int], None]) -> Image.Image:
    """A synthetic 1024 px app icon (square; the card rounds it), standing in for an iTunes lookup."""
    icon = vgrad((1024, 1024), top, bottom)
    glyph(ImageDraw.Draw(icon), 1024)
    return icon


def ring_glyph(d: ImageDraw.ImageDraw, s: int) -> None:
    """An abstract ring and plus: a synthetic stand-in icon."""
    c, r, w = s * 0.46, s * 0.25, s * 0.075
    d.ellipse([c - r, s / 2 - r, c + r, s / 2 + r], outline=(255, 255, 255), width=round(w))
    px, py, pl, pw = s * 0.74, s * 0.30, s * 0.10, s * 0.05
    d.rectangle([px - pl, py - pw / 2, px + pl, py + pw / 2], fill=(255, 214, 120))
    d.rectangle([px - pw / 2, py - pl, px + pw / 2, py + pl], fill=(255, 214, 120))


def monogram(app: str, bundle: str) -> Image.Image:
    """The fallback icon: the app's initial on a gradient whose hue is stable per bundle id."""
    hue = MONO_HUES[int(hashlib.sha1(bundle.encode()).hexdigest(), 16) % len(MONO_HUES)]
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in _rgb(hue)))
    top = colorsys.hls_to_rgb(h, min(0.62, l + 0.08), s)
    bottom = colorsys.hls_to_rgb(h, max(0.30, l - 0.14), s)
    hexs = ["#" + "".join(f"{round(c * 255):02x}" for c in rgb) for rgb in (top, bottom)]
    icon = vgrad((1024, 1024), *hexs)
    letter = next((ch for ch in app if ch.isalnum()), "?").upper()
    ImageDraw.Draw(icon).text((512, 512), letter, font=load_font(SEMIBOLD, 540), fill=(255, 255, 255), anchor="mm")
    return icon


def movie_still() -> Image.Image:
    """A synthetic 16:9 still: dusk skyline."""
    w, h = 1920, 1080
    img = vgrad((w, h), "#1d2a4a", "#c9774a")
    d = ImageDraw.Draw(img)
    d.ellipse([1180, 520, 1500, 840], fill=(246, 196, 128))
    for i, (x, bw, bh) in enumerate([(80, 160, 420), (260, 120, 560), (400, 220, 360), (660, 140, 700), (820, 200, 480),
                                     (1040, 120, 380), (1560, 180, 520), (1760, 140, 640)]):
        d.rectangle([x, h - bh, x + bw, h], fill=(22, 18, 30) if i % 2 else (30, 24, 40))
    d.rectangle([0, h - 140, w, h], fill=(16, 13, 22))
    return img


# ---- painting -------------------------------------------------------------------------------------------

def _ramp(y: float, y0: float, y1: float, a0: float, a1: float) -> float:
    return a0 + (a1 - a0) * max(0.0, min(1.0, (y - y0) / max(1e-6, y1 - y0)))


class Canvas:
    def __init__(self) -> None:
        self.k = SS
        self.img = Image.new("RGB", (FRAME * SS, FRAME * SS), _rgb(BG))

    def px(self, v: float) -> int:
        return js_round(v * self.k)

    def op(self, op: Text | Rect) -> None:
        paint_op(self.img, op, self.k)

    def text(self, s: str, size: float, weight: int, color: str, x: float, base: float, align: str = "left") -> float:
        self.op(Text(round(x), round(base), size, weight, color, s, align))  # type: ignore[arg-type]
        return measure(s, size, weight)

    def runs(self, runs: list[tuple[str, str]], size: float, x: float, base: float) -> None:
        for s, color in runs:
            x += self.text(s, size, SEMIBOLD, color, x, base)

    def scrim(self, y0: float, y1: float, a0: float, a1: float, color: str = BG) -> None:
        mask = row_mask(self.img.width, self.img.height, lambda y: _ramp(y, y0, y1, a0, a1), 1 / self.k)
        self.img.paste(_rgb(color), (0, 0, *self.img.size), mask)

    def wash(self, art: Image.Image) -> None:
        small = cover(art.convert("RGB"), 24, 24).filter(ImageFilter.GaussianBlur(6))
        self.img = Image.blend(Image.new("RGB", self.img.size, _rgb(tint(art))),
                               small.resize(self.img.size, Image.BICUBIC), WASH_MIX)

    def glow(self, source: Image.Image) -> None:
        """No artwork: the icon's colour as a soft light from behind the icon, falling to the background."""
        r, g, b = source.convert("RGB").resize((1, 1), Image.LANCZOS).getpixel((0, 0))
        h, _, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        rgb = colorsys.hls_to_rgb(h, GLOW["lightness"], min(s, GLOW["saturation"]))
        n = 256
        cx, cy, rad = GLOW["cx"] * n, GLOW["cy"] * n, GLOW["radius"] * n
        mask = Image.new("L", (n, n))
        mask.putdata([round(255 * GLOW["alpha"] * max(0.0, 1 - math.hypot(x - cx, y - cy) / rad) ** 1.6)
                      for y in range(n) for x in range(n)])
        mask = mask.resize(self.img.size, Image.BICUBIC)
        self.img.paste(tuple(round(c * 255) for c in rgb), (0, 0, *self.img.size), mask)

    def picture(self, image: Image.Image, x: float, y: float, w: float, h: float, r: float, shadow: bool = True,
                fade: tuple[float, float] | None = None) -> None:
        X, Y, Wp, Hp = (self.px(v) for v in (x, y, w, h))
        mask = rounded_mask((Wp, Hp), r * self.k) if r else Image.new("L", (Wp, Hp), 255)
        if shadow:
            sh = Image.new("L", self.img.size, 0)
            sh.paste(js_round(255 * 0.5), (X, Y + self.px(16)), mask)
            self.img.paste((0, 0, 0), (0, 0, *self.img.size), sh.filter(ImageFilter.GaussianBlur(28 * self.k / 2)))
        if fade:
            y0, y1 = fade
            fm = row_mask(Wp, Hp, lambda rr: _ramp(rr, y0 - y, y1 - y, 1.0, 0.0), 1 / self.k)
            mask = Image.composite(fm, Image.new("L", mask.size, 0), mask)
        self.img.paste(cover(image.convert("RGB"), Wp, Hp), (X, Y), mask)

    def bleed_right(self, image: Image.Image, h: float, fade_end: float) -> None:
        """Portrait art cover-fitted to height `h` against the right edge; its left edge and foot fade out."""
        w = h * image.width / image.height
        x0 = FRAME - w
        X, Wp, Hp = self.px(x0), self.px(w), self.px(h)
        side = Image.new("L", (256, 1))
        side.putdata([round(255 * _ramp(i / 255 * w, 0, POSTER_SIDE_FADE, 0, 1) ** 1.4) for i in range(256)])
        side = side.resize((Wp, Hp), Image.BICUBIC)
        foot = row_mask(Wp, Hp, lambda r: _ramp(r, fade_end - POSTER_FADE, fade_end, 1.0, 0.0), 1 / self.k)
        mask = Image.composite(side, Image.new("L", side.size, 0), foot)
        self.img.paste(cover(image.convert("RGB"), Wp, Hp), (X, 0), mask)

    def icon(self, image: Image.Image, x: float, y: float, side: float) -> None:
        X, Y, S = self.px(x), self.px(y), self.px(side)
        mask = rounded_mask((S, S), ICON_R * side * self.k)
        self.img.paste(image.convert("RGB").resize((S, S), Image.LANCZOS), (X, Y), mask)
        # a hairline keeps a dark icon's edge on a dark wash
        ring = Image.new("L", (S, S), 0)
        ImageDraw.Draw(ring).rounded_rectangle([0, 0, S - 1, S - 1], radius=ICON_R * side * self.k, outline=38,
                                               width=max(1, self.k))
        self.img.paste((255, 255, 255), (X, Y), ring)

    def done(self) -> Image.Image:
        return self.img.resize((FRAME, FRAME), Image.LANCZOS)


# ---- the card -------------------------------------------------------------------------------------------

def clock(c: Canvas, now: str) -> None:
    c.text(now, CLOCK.size, CLOCK.weight, TEXT, FRAME / 2, CLOCK.base, "center")


def times(it: Item) -> tuple[str, str]:
    def fmt(sec: float) -> str:
        sec = max(0, int(sec))
        h, m, s = sec // 3600, sec // 60 % 60, sec % 60
        return f"{h}:{m:02d}:{s:02d}" if (it.duration or 0) >= 3600 else f"{sec // 60}:{s:02d}"
    return fmt(it.position), "−" + fmt((it.duration or 0) - it.position)


def progress(c: Canvas, it: Item) -> None:
    f = it.position / it.duration if it.duration else 0
    c.op(Rect(MARGIN, BAR_Y, W, BAR_H, BAR_H / 2, "#ffffff", 0.16))
    c.op(Rect(MARGIN, BAR_Y, round(max(BAR_H, W * f)), BAR_H, BAR_H / 2, GOLD))
    a, b = times(it)
    c.text(a, TIMES.size, TIMES.weight, TEXT, MARGIN, TIMES.base)
    c.text(b, TIMES.size, TIMES.weight, TEXT2, FRAME - MARGIN, TIMES.base, "right")


def icon_for(it: Item) -> Image.Image:
    return it.icon if it.icon is not None else monogram(it.app, it.bundle)


def app_row(c: Canvas, it: Item, x: float, bottom: float, side: float, name_px: float, max_w: float) -> None:
    c.icon(icon_for(it), x, bottom - side, side)
    nx = x + side + (APP_GAP if side < 100 else NOART_GAP)
    c.text(np_ellipsize(it.app, name_px, SEMIBOLD, max_w - (nx - x), measure), name_px, SEMIBOLD, TEXT2, nx,
           bottom - side / 2 + cap(name_px, SEMIBOLD) / 2)


def text_block(c: Canvas, it: Item, *, with_app: bool) -> tuple[float, float]:
    """Bottom-anchored on DETAIL_BASE. Returns (hero cap top, top of the whole block)."""
    hero, detail = hero_and_detail(it)
    base = DETAIL_BASE
    if detail:
        dpx, runs = fit_detail(detail, DETAIL)
        c.runs(runs, dpx, MARGIN, base)
        base -= cap(dpx, SEMIBOLD) + GAP_HERO_DETAIL
    hpx, lines = fit_hero(hero, HERO_ONE, HERO_TWO)
    lead = round(hpx * HERO_LEAD)
    for i, line in enumerate(reversed(lines)):
        c.text(line, hpx, BOLD, TEXT, MARGIN, base - i * lead)
    hero_top = base - (len(lines) - 1) * lead - cap(hpx, BOLD)
    if not with_app:
        return hero_top, hero_top
    app_bottom = hero_top - GAP_APP_HERO
    app_row(c, it, MARGIN, app_bottom, APP_ICON, APP_NAME, W)
    return hero_top, app_bottom - APP_ICON


def card_art(it: Item, framed: bool = False) -> Image.Image:
    c = Canvas()
    art = it.art
    assert art is not None
    c.wash(art)
    aspect = art.width / art.height
    if aspect >= WIDE_MIN:  # landscape: bleed from the top, fade into the wash
        hero_top, top = text_block(_Probe(), it, with_app=True)
        c.scrim(top - SCRIM_RAMP, top, 0, SCRIM_ALPHA)
        fade_end = min(top - 24, BLEED_H)
        c.picture(art, 0, 0, FRAME, BLEED_H, 0, shadow=False, fade=(fade_end - BLEED_FADE, fade_end))
        c.scrim(*TOP_SCRIM)
        text_block(c, it, with_app=True)
    elif aspect < 0.9 and not framed:  # portrait: bleeds in from the right, the text block over its fade
        hero_top, top = text_block(_Probe(), it, with_app=True)
        c.scrim(top - SCRIM_RAMP, top, 0, SCRIM_ALPHA)
        c.bleed_right(art, POSTER_H, min(POSTER_H, hero_top + 24))
        c.scrim(*TOP_SCRIM)
        text_block(c, it, with_app=True)
    elif aspect < 0.9:  # portrait poster, alternative: framed at the left, the app row beside its foot
        hero_top, _ = text_block(_Probe(), it, with_app=False)
        c.scrim(hero_top - SCRIM_RAMP, hero_top, 0, SCRIM_ALPHA)
        h = hero_top - ART_GAP - ART_TOP
        w = round(h * aspect)
        c.picture(art, MARGIN, ART_TOP, w, h, ART_R)
        text_block(c, it, with_app=False)
        x = MARGIN + w + POSTER_APP_GAP
        app_row(c, it, x, ART_TOP + h, APP_ICON, APP_NAME, FRAME - MARGIN - x)
    else:  # square (music): v2's centred tile, unchanged apart from the app row
        hero_top, top = text_block(_Probe(), it, with_app=True)
        c.scrim(top - SCRIM_RAMP, top, 0, SCRIM_ALPHA)
        h = top - ART_GAP - ART_TOP
        c.picture(art, (FRAME - h) / 2, ART_TOP, h, h, ART_R)
        text_block(c, it, with_app=True)
    clock(c, it.now)
    progress(c, it)
    return c.done()


def card_noart(it: Item) -> Image.Image:
    c = Canvas()
    c.glow(icon_for(it))
    hero, detail = hero_and_detail(it)
    hpx, lines = fit_hero(hero, NOART_ONE, NOART_TWO)
    lead = round(hpx * HERO_LEAD)
    dpx, runs = fit_detail(detail, NOART_DETAIL) if detail else (0, [])
    hero_h = cap(hpx, BOLD) + (len(lines) - 1) * lead
    block = NOART_ICON + NOART_GAP_HERO + hero_h + (GAP_HERO_DETAIL + cap(dpx, SEMIBOLD) if detail else 0)
    top_limit = CLOCK.base + 40
    top = top_limit + (BAR_Y - 56 - top_limit - block) / 2
    app_row(c, it, MARGIN, top + NOART_ICON, NOART_ICON, NOART_NAME, W)
    base = top + NOART_ICON + NOART_GAP_HERO + cap(hpx, BOLD)
    for i, line in enumerate(lines):
        c.text(line, hpx, BOLD, TEXT, MARGIN, base + i * lead)
    if detail:
        c.runs(runs, dpx, MARGIN, base + (len(lines) - 1) * lead + GAP_HERO_DETAIL + cap(dpx, SEMIBOLD))
    clock(c, it.now)
    progress(c, it)
    return c.done()


class _Probe(Canvas):
    """Runs the text layout for its geometry without painting."""

    def __init__(self) -> None:  # noqa: D107
        self.k = SS

    def op(self, op: Text | Rect) -> None:
        pass

    def icon(self, *a: object) -> None:
        pass


def card(it: Item, framed: bool = False) -> Image.Image:
    return card_art(it, framed) if it.art is not None else card_noart(it)


# ---- states ---------------------------------------------------------------------------------------------

def states() -> dict[str, tuple[Item, NpState | None, Image.Image | None]]:
    poster = Image.open(ROOT / "tests/fixtures/np/art-movie.png").convert("RGB")  # synthetic 2:3
    music = Image.open(ROOT / "tests/fixtures/np/art-music.png").convert("RGB")
    still = movie_still()
    example_icon = placeholder_icon("#3b3f9e", "#17183f", ring_glyph)
    ds9 = "Star Trek: Deep Space Nine"
    ep = dict(series=ds9, season=2, episode=5, title="Cardassians", position=12 * 60 + 40, duration=45 * 60 + 31)
    # v2 inputs as a player app sends them: title = episode, artist = series, album = "Season N"
    v2_ep = dict(status="connected", play_state="playing", app_id="com.example.player", app_name="Example+",
                 title="Cardassians", artist=ds9, album="Season 2", position=12 * 60 + 40, duration=45 * 60 + 31,
                 updated_at=NOW)
    return {
        "a-tv-poster": (Item("Example+", "com.example.player", example_icon, art=poster, **ep),
                        NpState(**v2_ep, artwork_hash="p"), poster),
        "a2-tv-poster-framed": (Item("Example+", "com.example.player", example_icon, art=poster, **ep), None, poster),
        "b-tv-noart": (Item("Example+", "com.example.player", example_icon, **ep), NpState(**v2_ep), None),
        "c-title-only": (Item("Example+", "com.example.player", example_icon, title=ds9, position=12 * 60 + 40,
                              duration=45 * 60 + 31),
                         NpState(**{**v2_ep, "title": ds9, "artist": None, "album": None}), None),
        "c2-title-only-no-icon": (Item("Example+", "com.example.player", None, title=ds9, position=12 * 60 + 40,
                                       duration=45 * 60 + 31), None, None),
        "d-movie-still": (Item("Example+", "com.example.player", example_icon, title="Metropolis", art=still,
                               position=62 * 60 + 10, duration=2 * 3600 + 33 * 60),
                          NpState(**{**v2_ep, "title": "Metropolis", "artist": None, "album": None,
                                     "position": 62 * 60 + 10, "duration": 2 * 3600 + 33 * 60, "artwork_hash": "m"}),
                          still),
        "e-music": (Item("Music", "com.apple.Music", None, title="Glass Horizon", artist="The Quiet Hours",
                         album="Low Tide", position=102, duration=231, art=music),
                    NpState(status="connected", play_state="playing", app_id="com.apple.Music", app_name="Music",
                            title="Glass Horizon", artist="The Quiet Hours", album="Low Tide", position=102,
                            duration=231, artwork_hash="music", updated_at=NOW), music),
    }


NOW = datetime(2026, 12, 7, 2, 14, tzinfo=timezone.utc)  # 9:14 PM in New York
TZ = ZoneInfo("America/New_York")


def v2_render(state: NpState, art: Image.Image | None) -> Image.Image:
    decoded = None
    if art is not None:
        buf = io.BytesIO()
        art.save(buf, "PNG")
        decoded = decode_artwork(buf.getvalue())
    return NowPlayingRenderer(FRAME, TZ).render(state, NOW, artwork=decoded, device="Living Room").image


def delivery(v3: bool) -> Image.Image:
    from card_scenes import SCENES, render_scene

    old = delivery_layout.CLOCK
    delivery_layout.CLOCK = CLOCK if v3 else old
    try:
        return render_scene(SCENES["delivery-near"], FRAME).image
    finally:
        delivery_layout.CLOCK = old


# ---- contact sheet --------------------------------------------------------------------------------------

def contact(pairs: list[tuple[str, Image.Image | None, Image.Image]], out: Path) -> None:
    tile, pad, label = 480, 24, 56
    cols = 2  # pairs per row
    rows = math.ceil(len(pairs) / cols)
    pw = 2 * tile + pad
    sheet = Image.new("RGB", (cols * pw + (cols + 1) * 48, rows * (tile + label + pad) + 96), (24, 24, 27))
    d = ImageDraw.Draw(sheet)
    d.text((48, 36), "Now Playing v3 — each pair: v2 today (left) · v3 proposal (right). Synthetic art and icons.",
           font=load_font(SEMIBOLD, 26), fill=_rgb(TEXT))
    for i, (name, before, after) in enumerate(pairs):
        x = 48 + (i % cols) * (pw + 48)
        y = 96 + (i // cols) * (tile + label + pad)
        d.text((x, y + 30), name, font=load_font(SEMIBOLD, 24), fill=_rgb(TEXT2))
        for j, im in enumerate((before, after)):
            box = (x + j * (tile + pad), y + label)
            if im is None:
                d.rounded_rectangle([*box, box[0] + tile, box[1] + tile], 12, outline=(60, 60, 66), width=2)
                d.text((box[0] + tile / 2, box[1] + tile / 2), "same as v2 above", font=load_font(MEDIUM, 22),
                       fill=_rgb(TEXT2), anchor="mm")
            else:
                sheet.paste(im.resize((tile, tile), Image.LANCZOS), box)
    sheet.save(out)


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    pairs: list[tuple[str, Image.Image | None, Image.Image]] = []
    for name, (item, state, art) in states().items():
        v3 = card(item, framed=name.startswith("a2"))
        v3.save(out / f"v3-{name}.png")
        before = v2_render(state, art) if state is not None else None
        if before is not None:
            before.save(out / f"v2-{name}.png")
        pairs.append((name, before, v3))
    d2, d3 = delivery(False), delivery(True)
    d2.save(out / "v2-delivery-near.png")
    d3.save(out / "v3-delivery-near.png")
    pairs.append(("delivery-near (shared clock)", d2, d3))
    contact(pairs, out / "contact.png")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
