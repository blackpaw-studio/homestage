"""HeaderWatch: tells a feed when the header alone changed, and repaints it without re-running the inner renderer.

A feed owns one per renderer. When an activity starts, ends or changes, the header's key changes and the feed
calls `repaint`: the cached inner frame with a fresh header, which costs a fraction of a full render. A renderer
with no header (a test double) never reports a change.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from director.card.header.renderer import HeaderedRenderer
from director.card.render import RenderResult
from director.clock import Clock

HEADER_INTERVAL_S = 1.0  # at most one header-only repaint per second


class HeaderWatch:
    def __init__(self, renderer: Any, clock: Clock, on_change: Callable[[], None]) -> None:
        self._renderer = renderer if isinstance(renderer, HeaderedRenderer) else None
        self._clock = clock
        self._on_change = on_change
        self._seen: object = None
        self._remove: Callable[[], None] | None = None

    def start(self) -> None:
        if self._renderer is not None and self._remove is None:
            self.sync()
            self._remove = self._renderer.add_header_listener(self._heard)

    def stop(self) -> None:
        remove, self._remove = self._remove, None
        if remove is not None:
            remove()

    def sync(self) -> None:
        """Note the header as it is now: a full render has just painted it."""
        if self._renderer is not None:
            self._seen = self._renderer.header_key(self._clock.now())

    def repaint(self) -> RenderResult | None:
        """The last inner frame under the header as it is now; None when there is nothing to repaint."""
        if self._renderer is None:
            return None
        self.sync()
        return self._renderer.repaint(self._clock.now())

    def _heard(self) -> None:
        assert self._renderer is not None
        key = self._renderer.header_key(self._clock.now())
        if key != self._seen:
            self._seen = key
            self._on_change()
