"""Measure the director's CPU at 15 vs 30 fps: the real Remuxer, feeds, render pool and ffmpeg, a fake HA.

    uv run --frozen python scripts/header-cpu.py --case idle --fps 15 30 --seconds 60 --runs 3
    uv run --frozen python scripts/header-cpu.py --case all --fps 15 30 --seconds 10 --warmup 5 --runs 1

Cases (the `-transitions` ones toggle one activity every second, so the header is moving most of the time):

    idle, transitions         a card at rest with only the clock / with an activity toggling
    np, np-transitions        the Now Playing card
    stream-card,              a composite stream (a local 1080p30 test pattern) under a frosted-panel overlay
    stream-transitions

`--fps` sets the encoder's `card_fps` and the feeds' burst pace (BURST_INTERVAL_S = 0.5 / fps); production code has
no knob for either. Runs are interleaved (15, 30, 15, 30, ...) so host drift cancels. CPU is user+system time of
this process and of the Remuxer's ffmpeg over the window after the warm-up, in percent of one core; the test
pattern's own ffmpeg and file server are not counted.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from director.activities.board import ActivityBoard  # noqa: E402
from director.activities.rotation import CompactRotation  # noqa: E402
from director.card import feed as card_feed_module  # noqa: E402
from director.card import header_feed as header_feed_module  # noqa: E402
from director.card import np_feed as np_feed_module  # noqa: E402
from director.card.feed import CardFeed, FeedDeps  # noqa: E402
from director.card.header.renderer import HeaderedRenderer  # noqa: E402
from director.card.header.source import ActivityHeader  # noqa: E402
from director.card.np_feed import NowPlayingFeed, NpFeedDeps  # noqa: E402
from director.card.panel_render import OVERLAY_SIZE  # noqa: E402
from director.card.render import RenderResult  # noqa: E402
from director.card.render_pool import RenderPool  # noqa: E402
from director.clock import SystemClock  # noqa: E402
from director.map_tiles import MapTiles  # noqa: E402
from director.remuxer import CardParams, CompositeParams, Remuxer  # noqa: E402
from tests.header_trace import GARAGE, SOURCE  # noqa: E402
from tests.test_card_feed import FakeHa, ent  # noqa: E402
from tests.test_np_feed import PLAYING, FakeLive  # noqa: E402

TZ = ZoneInfo("UTC")
CARD_SIDE = 1088
TOGGLE_S = 1.0
STREAM_FPS = 30
CASES = {  # name -> (kind, toggling)
    "idle": ("card", False), "transitions": ("card", True),
    "np": ("np", False), "np-transitions": ("np", True),
    "stream-card": ("stream", False), "stream-transitions": ("stream", True),
}
BURST_MODULES = (card_feed_module, header_feed_module, np_feed_module)


# ---- CPU ---------------------------------------------------------------------------------------------------------


def child_cpu_s(pid: int) -> float:
    """User+system seconds a process has used so far (Linux: /proc; elsewhere: ps)."""
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        fields = stat.read_text().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    out = subprocess.run(["ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True, check=True).stdout
    minutes, _, seconds = out.strip().partition(":")
    return int(minutes) * 60 + float(seconds)


# ---- the rig -----------------------------------------------------------------------------------------------------


class Plain:
    """An inner renderer that draws a flat frame of `size` (RGB for a card, RGBA for an overlay)."""

    def __init__(self, mode: str, size: tuple[int, int]) -> None:
        self._mode, self._size = mode, size

    def render(self, *_, **__) -> RenderResult:
        return RenderResult(Image.new(self._mode, self._size, (30, 30, 40, 0)[:len(self._mode)]), None, ())


class PlainNp(Plain):
    def render(self, state, now, *, artwork, device, icon=None) -> RenderResult:
        return super().render()


@dataclass
class Rig:
    remuxer: Remuxer
    params: CardParams | CompositeParams
    ha: FakeHa
    procs: list


def build_rig(kind: str, out_dir: str, fps: int, pool: RenderPool, stream_url: str | None) -> Rig:
    clock, ha = SystemClock(), FakeHa()
    ha.data = {**ha.data, "cover.garage": ent("closed")}
    board = ActivityBoard(lambda: (GARAGE,), ha)
    header = ActivityHeader(TZ, board, rotation=CompactRotation(clock.monotonic, lambda: 10.0))
    procs: list = []

    async def spawn(*argv, **kwargs):
        proc = await asyncio.create_subprocess_exec(*argv, **kwargs)
        procs.append(proc)
        return proc

    def card_deps(inner) -> FeedDeps:
        return FeedDeps(renderer=HeaderedRenderer(inner, header, clock), ha=ha, images=None, tiles=None, clock=clock,
                        map_tiles=MapTiles("https://t/{z}/{x}/{y}", "a"), api_key=None, pool=pool)

    common = dict(spawn=spawn, clock=clock, card_fps=fps, ready_timeout_s=60.0)
    if kind == "np":
        live = FakeLive()
        live.states["den"] = PLAYING

        def np_feed(_: str):
            renderer = HeaderedRenderer(PlainNp("RGB", (CARD_SIDE, CARD_SIDE)), header, clock)
            return NowPlayingFeed("den", NpFeedDeps(renderer, live, clock, pool))

        return Rig(Remuxer(out_dir, "http://localhost/", card_feeds=np_feed, **common), CardParams("den"), ha, procs)
    if kind == "stream":
        feed = lambda _: CardFeed(SOURCE, card_deps(Plain("RGBA", OVERLAY_SIZE)))
        params = CompositeParams("bench", stream_url, None, None, panel=True)
        return Rig(Remuxer(out_dir, "http://localhost/", overlay_feeds=feed, **common), params, ha, procs)
    feed = lambda _: CardFeed(SOURCE, card_deps(Plain("RGB", (CARD_SIDE, CARD_SIDE))))
    return Rig(Remuxer(out_dir, "http://localhost/", card_feeds=feed, **common), CardParams("bench"), ha, procs)


async def toggle(ha: FakeHa) -> None:
    state = "open"
    while True:
        ha.change("cover.garage", ent(state))
        state = "closed" if state == "open" else "open"
        await asyncio.sleep(TOGGLE_S)


@contextlib.contextmanager
def test_stream():
    """A local live 1080p30 HLS stream, made by processes whose CPU is not measured."""
    root = tempfile.mkdtemp(prefix="header-cpu-")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    gen = subprocess.Popen(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-re", "-f", "lavfi", "-i",
         f"testsrc2=size=1920x1080:rate={STREAM_FPS}", "-c:v", "libx264", "-preset", "ultrafast", "-g", "60",
         "-pix_fmt", "yuv420p", "-f", "hls", "-hls_time", "2", "-hls_list_size", "6",
         "-hls_flags", "delete_segments+omit_endlist", f"{root}/live.m3u8"], **quiet)
    web = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", root], **quiet)
    try:
        deadline = time.monotonic() + 30
        while not Path(root, "live.m3u8").exists() and time.monotonic() < deadline:
            time.sleep(0.2)
        yield f"http://127.0.0.1:{port}/live.m3u8"
    finally:
        for proc in (gen, web):
            proc.terminate()
            proc.wait(timeout=10)
        shutil.rmtree(root, ignore_errors=True)


async def measure(case: str, fps: int, seconds: float, warmup: float, stream_url: str | None) -> tuple[float, float]:
    """CPU in percent of one core over `seconds`, after `warmup`: (this process, the Remuxer's ffmpeg)."""
    from concurrent.futures import ThreadPoolExecutor

    kind, toggling = CASES[case]
    out_dir = tempfile.mkdtemp(prefix="header-cpu-out-")
    pool = RenderPool(ThreadPoolExecutor(max_workers=2))
    rig = build_rig(kind, out_dir, fps, pool, stream_url)
    burst = 0.5 / fps
    toggler = None
    try:
        with contextlib.ExitStack() as stack:
            for module in BURST_MODULES:
                stack.enter_context(patch.object(module, "BURST_INTERVAL_S", burst))
            await rig.remuxer.start(rig.params)
            if toggling:
                toggler = asyncio.create_task(toggle(rig.ha))
            await asyncio.sleep(warmup)
            pids = [p.pid for p in rig.procs]
            own0, kids0, wall0 = time.process_time(), sum(child_cpu_s(p) for p in pids), time.monotonic()
            await asyncio.sleep(seconds)
            own1, kids1, wall1 = time.process_time(), sum(child_cpu_s(p) for p in pids), time.monotonic()
            return 100.0 * (own1 - own0) / (wall1 - wall0), 100.0 * (kids1 - kids0) / (wall1 - wall0)
    finally:
        if toggler is not None:
            toggler.cancel()
            await asyncio.gather(toggler, return_exceptions=True)
        await rig.remuxer.stop()
        pool.executor.shutdown(wait=True)
        shutil.rmtree(out_dir, ignore_errors=True)


# ---- the sweep ---------------------------------------------------------------------------------------------------


async def sweep(cases: list[str], fps_list: list[int], runs: int, seconds: float, warmup: float) -> dict:
    results: dict[str, dict[int, list[float]]] = {c: {f: [] for f in fps_list} for c in cases}
    for case in cases:
        with (test_stream() if CASES[case][0] == "stream" else contextlib.nullcontext()) as url:
            for _ in range(runs):
                for fps in fps_list:  # interleaved: 15, 30, 15, 30, ...
                    own, ffmpeg = await measure(case, fps, seconds, warmup, url)
                    results[case][fps].append(own + ffmpeg)
                    print(f"{case} @ {fps} fps: {own + ffmpeg:.1f} % (director {own:.1f}, ffmpeg {ffmpeg:.1f})",
                          file=sys.stderr, flush=True)
    return results


def table(results: dict, fps_list: list[int]) -> str:
    head = "| case | " + " | ".join(f"{f} fps (mean ± spread)" for f in fps_list) + (" | delta (pp) |" if len(fps_list) == 2 else " |")
    lines = [head, "|" + "---|" * (head.count("|") - 1)]
    for case, by_fps in results.items():
        cells = [f"{statistics.mean(by_fps[f]):.1f} ± {(max(by_fps[f]) - min(by_fps[f])) / 2:.1f} %" for f in fps_list]
        delta = [f"{statistics.mean(by_fps[fps_list[1]]) - statistics.mean(by_fps[fps_list[0]]):+.1f}"] if len(fps_list) == 2 else []
        lines.append("| " + " | ".join([case, *cells, *delta]) + " |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--case", default="idle", help=f"one of {', '.join(CASES)}, or all")
    ap.add_argument("--fps", type=int, nargs="+", default=[15, 30])
    ap.add_argument("--seconds", type=float, default=60.0, help="measured window")
    ap.add_argument("--warmup", type=float, default=10.0)
    ap.add_argument("--runs", type=int, default=3, help="runs per cell, interleaved across --fps")
    ap.add_argument("--out", type=Path, help="write the raw numbers here as JSON")
    args = ap.parse_args(argv)
    cases = list(CASES) if args.case == "all" else [args.case]
    unknown = [c for c in cases if c not in CASES]
    if unknown:
        ap.error(f"unknown case {unknown[0]!r}")
    if shutil.which("ffmpeg") is None:
        ap.error("ffmpeg is not on PATH")
    results = asyncio.run(sweep(cases, args.fps, args.runs, args.seconds, args.warmup))
    print(table(results, args.fps))
    if args.out:
        args.out.write_text(json.dumps(results, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
