"""What marks a replay frame as a replay: the photo stand-in and the "Replay · Fri 6:52 PM" tag. Pure."""

from __future__ import annotations

from datetime import datetime, tzinfo

from PIL import Image, ImageDraw

from director.card.fonts import load_font
from director.card.format import SEP, clock_time
from director.card.layout import BG, DESIGN, MAP, TEXT3, TILE, js_round
from director.card.render import corner_chip

PLACEHOLDER_LABEL = "Photo"
PLACEHOLDER_LABEL_SIZE = 0.22  # of the square's side
PLACEHOLDER_LABEL_WEIGHT = 600


def _rgb(hex_color: str) -> tuple[int, int, int]:
    return int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)


def photo_placeholder(px: int) -> Image.Image:
    """A neutral square labelled "Photo", standing in for the image entity (it has no history)."""
    square = Image.new("RGB", (px, px), _rgb(TILE))
    font = load_font(PLACEHOLDER_LABEL_WEIGHT, max(1, js_round(px * PLACEHOLDER_LABEL_SIZE)))
    ImageDraw.Draw(square).text((px / 2, px / 2), PLACEHOLDER_LABEL, font=font, fill=_rgb(TEXT3), anchor="mm")
    return square


def replay_label(at: datetime, tz: tzinfo) -> str:
    """"Replay · Fri 6:52 PM": the weekday and clock time of the replayed instant in the director's zone."""
    local = at.astimezone(tz)
    return f"Replay{SEP}{local.strftime('%a')} {clock_time(at, tz)}"


def replay_tag(frame: Image.Image, at: datetime, tz: tzinfo) -> Image.Image:
    """A copy of `frame` with the replay tag at the bottom-left, its left edge on the card's content margin."""
    tagged = frame.convert("RGB")
    corner_chip(tagged, replay_label(at, tz), frame.width / DESIGN, right=False, fill=TILE, side_inset=MAP.margin)
    return tagged
