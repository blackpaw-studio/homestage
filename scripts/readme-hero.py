"""Render the README hero (docs/images/hero.png): delivery, Now Playing and a progress card in a row.

Each card comes from the real renderer with the baseline scenes' inputs (tests/card_scenes.py,
tests/np_scenes.py). The delivery card is the only one that differs from its baseline (the progress card is its baseline scene): it is
moved to a public spot in downtown Portland, Oregon and drawn on real Mapbox tiles (the dark-v11
style the README recommends) instead of the procedural test tiles. Every position is synthetic:
the "home" pin is a public street corner, not anyone's home.

    MAPBOX_TOKEN=op://<vault>/<item>/credential op run -- \\
        uv run --frozen python scripts/readme-hero.py [--out docs/images/hero.png]

`pngquant` (optional) keeps the PNG small. The token is read from the environment only, never logged or written to disk.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from functools import cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.card_scenes import (  # noqa: E402
    D_COURIER, D_HOME, D_NOW, D_STORE, MAPBOX, SCENES, SEAMLESS_DELIVERY, TZ, FakeHaView, delivery_entities, ent,
    render_scene,
)
from tests.np_scenes import NP_SCENES, render_np_scene  # noqa: E402

MAPBOX_TILE = "https://api.mapbox.com/styles/v1/mapbox/dark-v11/tiles/256/{z}/{x}/{y}@2x?access_token={key}"
ANCHOR = (45.52, -122.68)  # downtown Portland, Oregon: a public spot standing in for "home"
ORIGIN = "Corner Noodle Bar"  # invented
CARD, GAP, RADIUS = 800, 64, 72  # output card side, gap between cards, corner radius (px)
SUPERSAMPLE = 4  # for the corner mask's anti-aliasing
FETCH_TIMEOUT_S = 15
USER_AGENT = "HomeStage-readme/1.0"

Tile = Callable[[int, int, int], Image.Image | None]


def moved(pos: tuple[float, float]) -> tuple[float, float]:
    """A baseline position moved by the same offset that takes the baseline home to ANCHOR."""
    return (pos[0] - D_HOME[0] + ANCHOR[0], pos[1] - D_HOME[1] + ANCHOR[1])


def mapbox_tiles(token: str) -> Tile:
    @cache
    def tile(z: int, x: int, y: int) -> Image.Image | None:
        url = MAPBOX_TILE.format(z=z, x=x, y=y, key=token)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_S) as response:
                return Image.open(BytesIO(response.read())).convert("RGBA")
        except urllib.error.HTTPError as err:  # the message carries no URL, so no token
            raise SystemExit(f"tile {z}/{x}/{y}: HTTP {err.code} {err.reason}") from None
        except (urllib.error.URLError, OSError) as err:
            raise SystemExit(f"tile {z}/{x}/{y}: {type(err).__name__}") from None
    return tile


def delivery_card(tile: Tile) -> Image.Image:
    """The baseline's Nearby frame (delivery-near), moved to ANCHOR, on real tiles."""
    from director.card.render import CardRenderer

    entities = {**delivery_entities("out_for_delivery", moved(D_COURIER["near"])),
                "sensor.seamless_restaurant": ent(ORIGIN, latitude=moved(D_STORE)[0], longitude=moved(D_STORE)[1])}
    ha = FakeHaView(home=ANCHOR, entities=entities)
    renderer = CardRenderer(1088, TZ)
    return renderer.render(SEAMLESS_DELIVERY, ha, D_NOW["near"], image=None, tile=tile, map_tiles=MAPBOX,
                           api_key=None).image


def rounded(card: Image.Image) -> Image.Image:
    big = CARD * SUPERSAMPLE
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), RADIUS * SUPERSAMPLE, fill=255)
    out = card.convert("RGBA").resize((CARD, CARD), Image.LANCZOS)
    out.putalpha(mask.resize((CARD, CARD), Image.LANCZOS))
    return out


def row(cards: list[Image.Image]) -> Image.Image:
    out = Image.new("RGBA", (len(cards) * CARD + (len(cards) - 1) * GAP, CARD), (0, 0, 0, 0))
    for i, card in enumerate(cards):
        out.alpha_composite(rounded(card), (i * (CARD + GAP), 0))
    return out


def shrink(path: Path) -> None:
    """pngquant, when installed, cuts the PNG to about a sixth with no visible banding; Pillow's RGBA
    quantizer bands the map and the halo, so without pngquant the PNG stays full colour."""
    pngquant = shutil.which("pngquant")
    if pngquant:
        subprocess.run([pngquant, "--quality=85-100", "--speed=1", "--force", "--ext=.png", str(path)], check=True)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "images" / "hero.png")
    args = parser.parse_args(argv)
    token = os.environ.get("MAPBOX_TOKEN")
    if not token:
        print("MAPBOX_TOKEN is not set: run under `op run` (see the docstring)", file=sys.stderr)
        return 2
    cards = [delivery_card(mapbox_tiles(token)),
             render_np_scene(NP_SCENES["np-music"]).image,
             render_scene(SCENES["progress-start-end"]).image]
    row(cards).save(args.out, optimize=True)
    shrink(args.out)
    print(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
