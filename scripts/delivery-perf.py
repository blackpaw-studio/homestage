"""Time delivery-card renders at 1088, settled and while animating.

    uv run --frozen python scripts/delivery-perf.py [--frames 200] [--resample lanczos|bilinear]

Settled: the same scene re-rendered from its own settled Motion (the base map is cached), as on
a minute tick. Animating: the courier steps 15 m toward home every frame, so the camera keeps easing and
the map recomposes every frame; plus crossfade frames (two overlays blended). Tiles are 512 px
RGBA (an @2x provider, as decoded by TileCache), already in memory. Budget: p95 ≤ 40 ms
settled, ≤ 120 ms animating.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from dataclasses import replace
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from director.card.delivery_render import CROSSFADE_S, Fade  # noqa: E402
from director.card.header.renderer import HeaderedRenderer  # noqa: E402
from director.card.render import CardRenderer  # noqa: E402
from director.card.service import with_header  # noqa: E402
from tests.card_scenes import D_COURIER, D_HOME, SCENES, TZ, fake_tile_2x, ent  # noqa: E402

SETTLED_BUDGET_MS, ANIMATING_BUDGET_MS = 40.0, 120.0
STEP_M = 15.0  # 30 m/s at 2 fps: every frame moves the camera target
M_PER_DEG = 111_195.0
FRAME_S = 0.5


@lru_cache(maxsize=None)
def tile(z: int, x: int, y: int) -> Image.Image:
    return fake_tile_2x(z, x, y)


def p95(xs: list[float]) -> float:
    return statistics.quantiles(xs, n=20)[-1]


def timed(fn) -> float:
    t = time.perf_counter()
    fn()
    return (time.perf_counter() - t) * 1000


def settled(renderer: HeaderedRenderer, name: str, frames: int) -> list[float]:
    s = SCENES[name]
    kw = dict(image=None, tile=tile, map_tiles=s.map_tiles, api_key=None)
    motion = renderer.render(s.card, s.ha, s.now, **kw).motion
    return [timed(lambda: renderer.render(s.card, s.ha, s.now + timedelta(seconds=FRAME_S), motion=motion, **kw))
            for _ in range(frames)]


def animating(renderer: HeaderedRenderer, name: str, key: str, frames: int) -> list[float]:
    s = SCENES[name]
    kw = dict(image=None, tile=tile, map_tiles=s.map_tiles, api_key=None)
    lat0, lon = D_COURIER[key]
    motion, now, out = None, s.now, []
    for i in range(frames + 1):
        lat = lat0 + (i * STEP_M / M_PER_DEG) * (1 if D_HOME[0] > lat0 else -1)
        ha = replace(s.ha, entities={**s.ha.entities, "device_tracker.delivery_courier":
                                     ent("not_home", latitude=lat, longitude=lon)})
        t = time.perf_counter()
        result = renderer.render(s.card, ha, now, motion=motion, **kw)
        if i:  # the first frame snaps; every later one eases
            out.append((time.perf_counter() - t) * 1000)
            assert result.animating, f"{name}: frame {i} settled; the timing would not be of easing"
        motion, now = result.motion, now + timedelta(seconds=FRAME_S)
    return out


def crossfade(renderer: HeaderedRenderer, frames: int) -> list[float]:
    s = SCENES["delivery-near"]
    kw = dict(image=None, tile=tile, map_tiles=s.map_tiles, api_key=None)
    base, _ = renderer.render(s.card, s.ha, s.now, **kw).motion  # (delivery motion, header motion)
    motion = (replace(base, fade=Fade("on_the_way", s.now - timedelta(seconds=CROSSFADE_S / 2))), None)
    return [timed(lambda: renderer.render(s.card, s.ha, s.now, motion=motion, **kw)) for _ in range(frames)]


def warm_up(frames: int) -> None:
    renderer = with_header(CardRenderer(1088, TZ), TZ)
    for name, key in (("delivery-otw", "otw"), ("delivery-near", "near"), ("delivery-door", "door")):
        animating(renderer, name, key, frames)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--frames", type=int, default=200)
    parser.add_argument("--resample", choices=("lanczos", "bilinear"), default="lanczos")
    args = parser.parse_args(argv)
    warm_up(args.frames)  # draw every procedural tile first, so the timings are of rendering alone
    inner = CardRenderer(1088, TZ)
    inner._delivery.resample = Image.BILINEAR if args.resample == "bilinear" else Image.LANCZOS  # noqa: SLF001
    renderer = with_header(inner, TZ)  # the budgets count the header too
    rows, ok = [], True
    for name in ("delivery-prep", "delivery-otw", "delivery-near", "delivery-door"):
        rows.append((f"settled {name}", settled(renderer, name, args.frames), SETTLED_BUDGET_MS))
    for name, key in (("delivery-otw", "otw"), ("delivery-near", "near"), ("delivery-door", "door")):
        rows.append((f"easing {name}", animating(renderer, name, key, args.frames), ANIMATING_BUDGET_MS))
    rows.append(("crossfade otw->near", crossfade(renderer, args.frames), ANIMATING_BUDGET_MS))
    print(f"resample while easing: {args.resample}, {args.frames} frames each, 1088 px")
    for label, xs, budget in rows:
        good = p95(xs) <= budget
        ok &= good
        print(f"{label:28s} median {statistics.median(xs):6.1f} ms  p95 {p95(xs):6.1f} ms  "
              f"budget {budget:5.0f}  {'ok' if good else 'OVER'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
