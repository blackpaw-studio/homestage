"""The event card's baked art, written by scripts/event-assets.py."""

from __future__ import annotations

from importlib import resources

from PIL import Image

COOL, WARM = "cool.png", "warm.png"  # the lake at dusk, with less and with more ember left in the sky
LANTERN = "lantern.png"  # one sky lantern, lit
GLOW = "glow.png"  # a lantern's light on the air around it, at full strength
EMBER = "ember.png"  # a soft round mask: where the sky is warmest


def load_art(name: str) -> Image.Image:
    """One asset, decoded. Not cached: a card holds what it needs and lets it go when it stops."""
    with resources.files(__name__).joinpath(name).open("rb") as file:
        image = Image.open(file)
        image.load()
    return image
