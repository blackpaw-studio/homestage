"""Render the card baseline frames: info and delivery (tests/card_scenes.py, tests/test_card_render.py),
the header with two activities at once (header-pair-*), and Now Playing (tests/np_scenes.py, tests/test_np_render.py).

Baselines are pinned: regenerating them changes what "correct" means, so it needs the
orchestrator's sign-off and a look at every frame first.

    uv run --frozen python scripts/card-baselines.py --out <dir>   # render to <dir> to inspect
    uv run --frozen python scripts/card-baselines.py --write       # overwrite tests/fixtures/cards/*.png
    uv run --frozen python scripts/card-baselines.py --write --only np-   # just the named ones
    uv run --frozen python scripts/card-baselines.py --write --only progress-image,progress-camera

The frames depend on the exact Pillow (and its bundled FreeType) pinned in uv.lock.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.card_scenes import (  # noqa: E402
    HEADER_PAIR_SCENES, PANEL_SCENES, SCENES, baseline_path, render_header_pair_scene, render_panel_scene, render_scene,
)
from tests.np_scenes import NP_SCENES, render_np_scene  # noqa: E402


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--out", type=Path, help="render the frames into this directory")
    target.add_argument("--write", action="store_true", help="overwrite the pinned baselines")
    parser.add_argument("--only", default="", help="only the scenes whose name starts with one of these (comma-separated)")
    args = parser.parse_args(argv)
    renders = {**{name: (render_scene, scene) for name, scene in SCENES.items()},
               **{name: (render_panel_scene, scene) for name, scene in PANEL_SCENES.items()},
               **{name: (render_np_scene, scene) for name, scene in NP_SCENES.items()},
               **{name: (render_header_pair_scene, scene) for name, scene in HEADER_PAIR_SCENES.items()}}
    for name, (render, scene) in sorted(renders.items()):
        if not name.startswith(tuple(args.only.split(","))):
            continue
        path = baseline_path(name) if args.write else args.out / f"{name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        render(scene).image.save(path, optimize=True)
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
