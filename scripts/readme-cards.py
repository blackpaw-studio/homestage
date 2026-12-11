"""Render every card image in the README: hero.png, cards-delivery.png and cards-more.png.

Each card comes from the real renderer with the baseline scenes' inputs (tests/card_scenes.py,
tests/np_scenes.py). The delivery frames are the only ones that differ from their baselines: they are
moved to a public spot in downtown Portland, Oregon and drawn on real Mapbox tiles (the dark-v11
style the README recommends) instead of the procedural test tiles, with an invented restaurant name.
Every position is synthetic: the "home" pin is a public street corner, not anyone's home.

    MAPBOX_TOKEN=op://<vault>/<item>/credential op run -- \\
        uv run --frozen python scripts/readme-cards.py [--out-dir docs/images] [--only hero cards-delivery ...]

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
from typing import NamedTuple

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.card_scenes import (  # noqa: E402
    D_COURIER, D_HOME, D_NOW, D_STORE, MAPBOX, SCENES, DELIVERY_APP, TZ, FakeHaView, delivery_entities, ent,
    render_scene,
)
from tests.np_scenes import NP_SCENES, render_np_scene  # noqa: E402

MAPBOX_TILE = "https://api.mapbox.com/styles/v1/mapbox/dark-v11/tiles/256/{z}/{x}/{y}@2x?access_token={key}"
ANCHOR = (45.52, -122.68)  # downtown Portland, Oregon: a public spot standing in for "home"
ORIGIN = "Corner Noodle Bar"  # invented
class Layout(NamedTuple):
    card: int  # output card side (px)
    gap: int  # between cards
    radius: int  # corner radius


WIDE = Layout(800, 64, 72)  # hero and cards-more
COMPACT = Layout(600, 48, 54)  # cards-delivery: four across
PHASES = (("prep", "picking_up_order", None), ("otw", "out_for_delivery", "otw"),
          ("near", "out_for_delivery", "near"), ("door", "dropoff_arrived", "door"))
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


def delivery_card(tile: Tile, key: str = "near", status: str = "out_for_delivery", courier: str | None = "near") -> Image.Image:
    """A baseline delivery frame (delivery-<key>), moved to ANCHOR, on real tiles."""
    from director.card.render import CardRenderer
    from director.card.service import with_header

    position = None if courier is None else moved(D_COURIER[courier])
    entities = {**delivery_entities(status, position),
                "sensor.delivery_restaurant": ent(ORIGIN, latitude=moved(D_STORE)[0], longitude=moved(D_STORE)[1])}
    ha = FakeHaView(home=ANCHOR, entities=entities)
    renderer = with_header(CardRenderer(1088, TZ), TZ)  # the header draws the clock
    return renderer.render(DELIVERY_APP, ha, D_NOW[key], image=None, tile=tile, map_tiles=MAPBOX,
                           api_key=None).image


def rounded(card: Image.Image, layout: Layout) -> Image.Image:
    big = layout.card * SUPERSAMPLE
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), layout.radius * SUPERSAMPLE, fill=255)
    out = card.convert("RGBA").resize((layout.card, layout.card), Image.LANCZOS)
    out.putalpha(mask.resize((layout.card, layout.card), Image.LANCZOS))
    return out


def row(cards: list[Image.Image], layout: Layout) -> Image.Image:
    step = layout.card + layout.gap
    out = Image.new("RGBA", (len(cards) * step - layout.gap, layout.card), (0, 0, 0, 0))
    for i, card in enumerate(cards):
        out.alpha_composite(rounded(card, layout), (i * step, 0))
    return out


def shrink(path: Path) -> None:
    """pngquant, when installed, cuts the PNG to about a sixth with no visible banding; Pillow's RGBA
    quantizer bands the map and the halo, so without pngquant the PNG stays full colour."""
    pngquant = shutil.which("pngquant")
    if pngquant:
        subprocess.run([pngquant, "--quality=85-100", "--speed=1", "--force", "--ext=.png", str(path)], check=True)


IMAGES: dict[str, tuple[Layout, Callable[[Tile], list[Image.Image]]]] = {
    "hero": (WIDE, lambda tile: [delivery_card(tile), render_np_scene(NP_SCENES["np-music"]).image,
                                 render_scene(SCENES["progress-start-end"]).image]),
    "cards-delivery": (COMPACT, lambda tile: [delivery_card(tile, key, status, courier)
                                              for key, status, courier in PHASES]),
    "cards-more": (WIDE, lambda tile: [render_np_scene(NP_SCENES["np-poster"]).image,
                                       render_scene(SCENES["progress-plain"]).image,
                                       render_np_scene(NP_SCENES["np-noart"]).image]),
}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "docs" / "images")
    parser.add_argument("--only", nargs="+", choices=sorted(IMAGES), default=sorted(IMAGES))
    args = parser.parse_args(argv)
    token = os.environ.get("MAPBOX_TOKEN")
    if not token:
        print("MAPBOX_TOKEN is not set: run under `op run` (see the docstring)", file=sys.stderr)
        return 2
    tile = mapbox_tiles(token)
    for name in args.only:
        layout, build = IMAGES[name]
        out = args.out_dir / f"{name}.png"
        row(build(tile), layout).save(out, optimize=True)
        shrink(out)
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
