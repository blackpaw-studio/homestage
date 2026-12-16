"""Render the card images for the docs site (site/src/assets/cards/) from the real card renderers.

Each image is one baseline scene from tests/card_scenes.py or tests/np_scenes.py, drawn with the procedural
test tiles and fixture data (no Mapbox token, no network), so the output is reproducible and shows only fake data.

    uv run --frozen python scripts/docs-cards.py [--out-dir site/src/assets/cards] [--only <name> ...]

Tutorial batches add their images by appending entries to their own dict below (one per tutorial key), so
parallel batches never edit the same lines. Each entry maps an output name to a function returning a PIL image.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.card_scenes import (  # noqa: E402
    HEADER_PAIR_SCENES, PANEL_SCENES, SCENES, render_header_pair_scene, render_panel_scene, render_scene,
)
from tests.np_scenes import NP_SCENES, render_np_scene  # noqa: E402

Render = Callable[[], Image.Image]


def scene(name: str) -> Render:
    return lambda: render_scene(SCENES[name]).image


def np_scene(name: str) -> Render:
    return lambda: render_np_scene(NP_SCENES[name]).image


def panel_scene(name: str) -> Render:
    return lambda: render_panel_scene(PANEL_SCENES[name]).image


def header_pair_scene(name: str) -> Render:
    return lambda: render_header_pair_scene(HEADER_PAIR_SCENES[name]).image


def scorebug_with_garage() -> Image.Image:
    """The header band at 9:14 with the clock on: the score as the island, a garage-door text activity as the pill.
    tests/pair_cases.py has the score first only with a bell pill, so this builds its own pair from the same pieces."""
    from datetime import timedelta
    from director.card.header.paint import paint_header
    from tests.card_scenes import header_backdrop
    from tests.test_header_island import TIMES, Ha, cover, garage, header
    from tests.test_header_score import game, score_activity

    now = TIMES["9:14"]
    ha = Ha(sensor__game=game(), cover__garage=cover(changed=now - timedelta(minutes=14)))
    pose = header(score_activity(), garage(), ha=ha, clock=True).pose(now, None)
    return paint_header(header_backdrop(), pose)


# Start here: what a first scene looks like on the HomeView.
START_HERE: dict[str, Render] = {
    "np-music": np_scene("np-music"),
    "progress-washer": scene("progress-start-end"),
}

# One dict per tutorial; the tutorial batches append to theirs.
T01_FIRST_RUN: dict[str, Render] = {}
T02_NOW_PLAYING: dict[str, Render] = {
    "np-tv": np_scene("np-tv"),
    "np-ha-music": np_scene("np-ha-music"),
}
T03_CAMERA: dict[str, Render] = {}
T04_RULES: dict[str, Render] = {}
T05_GALLERY_CARDS: dict[str, Render] = {
    "delivery-preparing": scene("delivery-prep"),
    "delivery-on-the-way": scene("delivery-otw"),
    "delivery-nearby": scene("delivery-near"),
    "delivery-at-door": scene("delivery-door"),
    "progress-percent": scene("progress-percent"),
    "progress-minutes-left": scene("progress-minutes"),
    "progress-finished": scene("progress-finished"),
}
T06_SPORTS: dict[str, Render] = {
    "scorebug": scorebug_with_garage,
}
T07_WEATHER: dict[str, Render] = {
    "weather-alert-rain": header_pair_scene("header-pair-alert+rain-914-clock"),
    "weather-rain-alert": header_pair_scene("header-pair-rain+alert-914-clock"),
}
T08_PLAY_NOW: dict[str, Render] = {}

IMAGES: dict[str, Render] = {
    **START_HERE, **T01_FIRST_RUN, **T02_NOW_PLAYING, **T03_CAMERA, **T04_RULES,
    **T05_GALLERY_CARDS, **T06_SPORTS, **T07_WEATHER, **T08_PLAY_NOW,
}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "site" / "src" / "assets" / "cards")
    parser.add_argument("--only", nargs="+", choices=sorted(IMAGES), default=sorted(IMAGES))
    args = parser.parse_args(argv)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for name in args.only:
        out = args.out_dir / f"{name}.png"
        IMAGES[name]().save(out, optimize=True)
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
