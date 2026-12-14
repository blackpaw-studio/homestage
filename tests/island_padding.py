"""The island's padding rule, measured: how far the content's ink sits from the capsule's edges.

Ink is the content alone (alpha above INK of 255), drawn at the frame's own size with no capsule, key line or
clock. The rule (README, "Padding rule"): at least INSET_V from the top and bottom edges, and at least EDGE from
either end of the capsule.
"""

from __future__ import annotations

from dataclasses import dataclass

from director.card.header.island import Content, Geometry, IslandPose
from director.card.header.shapes import mask
from director.card.header.tokens import EDGE, FRAME, INSET_V, RESERVE

INK = 64


@dataclass(frozen=True)
class Insets:
    top: float
    bottom: float
    left: float
    right: float

    def ok(self) -> bool:
        return self.within(EDGE, EDGE)

    def within(self, lead: float, trail: float) -> bool:
        """The ink keeps INSET_V from the top and bottom, `lead` from the left end and `trail` from the right."""
        return min(self.top, self.bottom) >= INSET_V and self.left >= lead - 0.5 and self.right >= trail - 0.5


def insets(island: IslandPose) -> Insets:
    return content_insets(island.geometry, island.content)


def content_insets(geo: Geometry, content: Content) -> Insets:
    ink = mask(content.prims, (FRAME, RESERVE)).point(lambda v: 255 if v > INK else 0)
    box = ink.getbbox()
    assert box is not None, "the island's content drew nothing"
    x0, y0, x1, y1 = box
    return Insets(top=y0 - geo.top, bottom=geo.top + geo.h - y1, left=x0 - geo.x0, right=geo.x1 - x1)
