"""The curves everything on the event card moves and fades along."""

from __future__ import annotations


def clamp(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def smooth(x: float) -> float:
    """0 to 1 over x = 0 to 1, starting and ending at rest."""
    x = clamp(x)
    return x * x * x * (x * (6 * x - 15) + 10)


def lerp(a: float, b: float, u: float) -> float:
    return a + (b - a) * u
