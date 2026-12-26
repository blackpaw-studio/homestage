"""A picture with soft edges, ready to be laid over a frame at any strength."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from PIL import Image

_STEPS = 64  # strengths a fade is drawn at


@lru_cache(maxsize=None)
def _scaled(step: int) -> list[int]:
    return [round(v * step / _STEPS) for v in range(256)]


def faded(mask: Image.Image, alpha: float) -> Image.Image:
    """`mask` at `alpha` of its strength."""
    step = round(alpha * _STEPS)
    return mask if step >= _STEPS else mask.point(_scaled(step))


@dataclass(frozen=True)
class Layer:
    rgb: Image.Image
    mask: Image.Image
    xy: tuple[int, int]

    @classmethod
    def of(cls, picture: Image.Image, xy: tuple[int, int]) -> "Layer":
        """`picture` (RGBA) with its top left corner at `xy`, trimmed to what can be seen."""
        box = picture.getchannel("A").getbbox() or (0, 0, 1, 1)
        seen = picture.crop(box)
        return cls(seen.convert("RGB"), seen.getchannel("A"), (xy[0] + box[0], xy[1] + box[1]))

    def draw(self, frame: Image.Image, alpha: float = 1.0, rise: int = 0) -> None:
        """`rise` is how far above its own place it goes."""
        if alpha > 0:
            frame.paste(self.rgb, (self.xy[0], self.xy[1] - rise), faded(self.mask, alpha))


def tinted(mask: Image.Image, rgb: tuple[int, int, int]) -> Image.Image:
    """An RGBA picture of one colour, as solid as `mask` says."""
    picture = Image.new("RGBA", mask.size, (*rgb, 0))
    picture.putalpha(mask)
    return picture
