"""HeaderedRenderer: any card renderer, with the shared header painted over its frame.

It keeps the inner frame as drawn without the header, so the header can be repainted alone (`repaint`) without
running the inner renderer again. Callers' `motion` is a pair here: (the inner renderer's, the header's).
"""

from __future__ import annotations

from dataclasses import replace
from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol

from director.card.header.motion import MotionTracker
from director.card.header.paint import paint_header
from director.card.header.source import HeaderSource
from director.card.render import RenderResult
from director.clock import Clock


class InnerRenderer(Protocol):
    def render(self, *args: Any, **kwargs: Any) -> RenderResult: ...


def _now(args: tuple) -> datetime:
    for arg in args:
        if isinstance(arg, datetime):
            return arg
    raise TypeError("render() needs the current time among its positional arguments")


class HeaderedRenderer:
    def __init__(self, inner: InnerRenderer, source: HeaderSource, clock: Clock | None = None) -> None:
        """`clock` times the header's transitions on its monotonic reading, so a step of the wall clock cannot stall
        or skip one. Without it (previews and replays, which never animate) the frame's own `now` is used."""
        self._inner = inner
        self._source = source
        self._clock = clock
        self._last: RenderResult | None = None  # the inner result, its image without the header
        self._tracker = MotionTracker()  # turns the source's header into the one to paint, mid-transition or not

    def render(self, *args: Any, **kwargs: Any) -> RenderResult:
        now = _now(args)
        if "motion" in kwargs:
            inner_motion, _header_motion = kwargs["motion"] or (None, None)
            kwargs = {**kwargs, "motion": inner_motion}
        result = self._inner.render(*args, **kwargs)
        self._last = result
        return self._painted(result, now, None)

    def with_clock(self, on: bool) -> "HeaderedRenderer":
        """A renderer over the same inner one with the clock on or off. It keeps no frame of its own yet."""
        return HeaderedRenderer(self._inner, self._source.with_clock(on), self._clock)

    def _mono(self, now: datetime) -> float:
        return now.timestamp() if self._clock is None else self._clock.monotonic()

    def header_key(self, now: datetime) -> object:
        """What decides the header's look apart from the time; a change means a repaint is due."""
        return self._source.key(now)

    def header_shown(self, key: object) -> object:
        """Which activity `key` puts on show; a change starts a transition."""
        return self._source.shown(key)

    def header_animating(self, now: datetime) -> bool:
        """Whether the header is mid-transition at `now`, so it wants repainting at the burst rate."""
        return self._tracker.animating(self._mono(now))

    def header_next_change(self, now: datetime) -> float | None:
        """Seconds until the header changes on its own (a rotation of the compact); None for never."""
        return self._source.next_change(now)

    def add_header_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call `listener` when the header's key may have changed; returns the remover."""
        return self._source.add_listener(listener)

    def repaint(self, now: datetime) -> RenderResult | None:
        """The last inner frame with the header repainted for `now`; None before the first render."""
        if self._last is None:
            return None
        return self._painted(self._last, now, None)

    def _painted(self, inner: RenderResult, now: datetime, header_motion: Any) -> RenderResult:
        pose = self._tracker.pose(self._source.pose(now, inner.content), self._mono(now))
        return replace(inner, image=paint_header(inner.image, pose), motion=(inner.motion, header_motion))
