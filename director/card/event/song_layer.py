"""The song now playing, on the water below the name: artwork, title and artist, drawn once per song."""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from director.card.event.choreography import SONG_FADE_S, song_alphas
from director.card.event.ease import smooth
from director.card.event.geometry import CENTRE, SIDE
from director.card.event.layer import Layer, tinted
from director.card.event.lettering import IVORY
from director.card.event.model import Song
from director.card.event.text import SONG_ARTIST, SONG_TITLE, fit_line, plain

SOFT = (230, 207, 168)
SHADE = (4, 13, 20)
_TOP = 872
_ART, _ART_RADIUS, _GAP = 160, 10, 36
_WIDTH = 960
_PAD = 48  # room for the shade around it
_TITLE_BASE, _ARTIST_BASE, _LONE_BASE = 76, 142, 106  # from _TOP; the last for a title without an artist


@dataclass(frozen=True)
class SongLayer:
    layer: Layer

    @classmethod
    def build(cls, song: Song) -> "SongLayer | None":
        """Safe on any thread. None when nothing in the title can be drawn."""
        title, artist = plain(song.title), plain(song.artist or "")
        if not title:
            return None
        beside = 0 if song.art is None else _ART + _GAP
        lines = [(fit_line(title, SONG_TITLE, _WIDTH - beside), _TITLE_BASE if artist else _LONE_BASE, IVORY)]
        if artist:
            lines.append((fit_line(artist, SONG_ARTIST, _WIDTH - beside), _ARTIST_BASE, SOFT))
        widths = [fitted.font.getlength(fitted.text) for fitted, _, _ in lines]
        left = round(CENTRE - (beside + max(widths)) / 2)
        size = SIDE, _ART + 2 * _PAD
        inks = []
        for (fitted, base, colour), width in zip(lines, widths):
            x = left + beside if beside else round(CENTRE - width / 2)
            ink = Image.new("L", size, 0)
            ImageDraw.Draw(ink).text((x, _PAD + base), fitted.text, font=fitted.font, fill=255, anchor="ls")
            inks.append((ink, colour))
        picture = tinted(_shade(size, [ink for ink, _ in inks], left if beside else None), SHADE)
        if song.art is not None:
            picture.alpha_composite(_cover(song.art), (left, _PAD))
        for ink, colour in inks:
            picture = Image.alpha_composite(picture, tinted(ink, colour))
        return cls(Layer.of(picture, (0, _TOP - _PAD)))


def _shade(size: tuple[int, int], inks: list[Image.Image], art_x: int | None) -> Image.Image:
    """A soft dark ground, so the glitter on the water never runs into the words."""
    shade = Image.new("L", size, 0)
    for ink in inks:
        shade = ImageChops.lighter(shade, ink.filter(ImageFilter.MaxFilter(9)))
    if art_x is not None:
        shade.paste(170, (art_x, _PAD, art_x + _ART, _PAD + _ART))
    return shade.filter(ImageFilter.GaussianBlur(14))


def _cover(art: Image.Image) -> Image.Image:
    """The artwork filling a rounded square."""
    big = Image.new("L", (_ART * 4, _ART * 4), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, _ART * 4 - 1, _ART * 4 - 1), _ART_RADIUS * 4, fill=255)
    cover = ImageOps.fit(art.convert("RGB"), (_ART, _ART), Image.Resampling.LANCZOS)
    cover.putalpha(big.resize((_ART, _ART), Image.Resampling.LANCZOS))
    return cover


@dataclass(frozen=True)
class SongView:
    """What the song area shows: `old` giving way to `new`, from the show time `since`. None is no song."""

    old: SongLayer | None = None
    new: SongLayer | None = None
    since: float = 0.0

    def draw(self, frame: Image.Image, t: float, rise: int = 0) -> None:
        elapsed = t - self.since
        was, now = song_alphas(elapsed)
        if self.old is None or self.new is None:  # nothing to make way for: take the whole time
            now = smooth(elapsed / SONG_FADE_S)
            was = 1 - now
        for song, alpha in ((self.old, was), (self.new, now)):
            if song is not None:
                song.layer.draw(frame, alpha, rise)


NO_SONG = SongView()
