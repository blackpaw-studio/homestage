"""One frame of the event card at any moment of its show.

A frame depends only on its arguments. What moves slowly is kept from one frame to the next, keyed by the moment it
was drawn for, and the refreshes take turns: the sky and its light on even frames, the water on odd ones. So the work
is spread out and no single frame has to do all of it. While the lanterns of the number are on their way, their light
is drawn every frame, because there it would visibly lag behind them.

Not thread-safe: a scene belongs to one feed and is drawn on one thread at a time.
"""

from __future__ import annotations

from PIL import Image, ImageChops

from director.card import ENCODE_FPS
from director.card.event.backdrop import SKY, WATER, Backdrop
from director.card.event.choreography import LanternPose, gather_at, is_travelling, poses
from director.card.event.digits import digit_slots
from director.card.event.ease import smooth
from director.card.event.geometry import HORIZON, SHRINK, SIDE
from director.card.event.lanterns import Lanterns
from director.card.event.lettering import Lettering
from director.card.event.messages import SONG_RISE, draw_messages, message_layers
from director.card.event.model import EventSpec
from director.card.event.song_layer import NO_SONG, SongView
from director.card.event.water import reflection

SONG_FROM_S = 2.6  # a song already playing joins the entrance here
_DAWN = (4, 10, 16)  # the card comes up from this
_DAWN_S = 1.6
_BACKDROP_EVERY = 6  # frames between refreshes of the slow drift in the sky


def _latest(n: int, every: int, offset: int = 0) -> int:
    """The last frame at or before `n` that is due a refresh; the first ones count as due at 0."""
    return max(0, n - (n - offset) % every)


class Scene:
    def __init__(self, spec: EventSpec, size: int = SIDE) -> None:
        self._size = size
        self._slots = () if spec.age is None else digit_slots(spec.age)
        self._backdrop = Backdrop()
        self._lanterns = Lanterns()
        self._lettering = Lettering(spec.name)
        self._messages = message_layers(spec.messages)
        self._song_rise = SONG_RISE if self._messages else 0
        self._kept: dict[str, tuple[object, Image.Image]] = {}

    def frame(self, t: float, song: SongView = NO_SONG) -> Image.Image:
        """The card `t` seconds into its show, as RGB at the size asked for."""
        n = round(t * ENCODE_FPS)
        t = n / ENCODE_FPS
        frame = Image.new("RGB", (SIDE, SIDE))
        frame.paste(self._sky(n), SKY[:2])
        frame.paste(self._water(n), WATER[:2])
        self._lanterns.draw(frame, self._poses(n))
        even = _latest(n, 2)
        self._lettering.draw(frame, t, even / ENCODE_FPS, self._focus(even))
        song.draw(frame, t, self._song_rise)
        draw_messages(self._messages, frame, t)
        if t < _DAWN_S:
            frame = Image.blend(Image.new("RGB", frame.size, _DAWN), frame, smooth(t / _DAWN_S))
        return frame if self._size == SIDE else frame.resize((self._size, self._size), Image.Resampling.LANCZOS)

    def _keep(self, what: str, key: object, draw) -> Image.Image:
        held = self._kept.get(what)
        if held is None or held[0] != key:
            held = self._kept[what] = (key, draw())
        return held[1]

    def _poses(self, n: int) -> tuple[LanternPose, ...]:
        return poses(n / ENCODE_FPS, self._slots)

    def _focus(self, n: int) -> float:
        return gather_at(n / ENCODE_FPS)[1] if self._slots else 0.0

    def _lit_at(self, n: int) -> int:
        """The frame whose light frame `n` shows."""
        return n if self._slots and is_travelling(n / ENCODE_FPS) else _latest(n, 2)

    def _light(self, lit: int) -> Image.Image:
        return self._keep("light", lit, lambda: self._lanterns.light(self._poses(lit)))

    def _sky(self, n: int) -> Image.Image:
        lit, drift = self._lit_at(n), _latest(n, _BACKDROP_EVERY)

        def draw() -> Image.Image:
            light = self._lanterns.with_near(self._light(lit), self._poses(lit))
            spread = light.resize((SIDE, HORIZON), Image.Resampling.BILINEAR, box=tuple(v / SHRINK for v in SKY))
            return ImageChops.screen(self._part("sky", SKY, drift), spread)

        return self._keep("lit sky", (lit, drift), draw)

    def _water(self, n: int) -> Image.Image:
        wet, drift = _latest(n, 2, 1), _latest(n, _BACKDROP_EVERY, 3)

        def draw() -> Image.Image:
            shine = reflection(self._light(self._lit_at(wet)), self._poses(wet), wet / ENCODE_FPS)
            return ImageChops.screen(self._part("water", WATER, drift), shine)

        return self._keep("lit water", (wet, drift), draw)

    def _part(self, name: str, box: tuple[int, int, int, int], n: int) -> Image.Image:
        return self._keep(name, n, lambda: self._backdrop.part(box, n / ENCODE_FPS))
