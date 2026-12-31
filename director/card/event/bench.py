"""Measure an event card on the machine it runs on: the real feed, remuxer and encoder, in a temporary directory.

    python -m director.card.event.bench --seconds 60 --age 100 --song
    python -m director.card.event.bench --new-year --from -15

New Year starts the given number of seconds from midnight, on a clock of its own, with no entity.

It prints one JSON line. `phases` groups the frames by what the show was doing; `late` is how many looks found the
next frame still being drawn. Nothing is published and no setting is read. It lives in the package because the
container image has neither the scripts nor the tests.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import resource
import statistics
import sys
import tempfile
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any

from PIL import Image, ImageDraw

from director.card import CARD_SIZE_DEFAULT
from director.card.event.choreography import GATHER_FIRST_S, gather_at, is_travelling
from director.card.event.feed import EventFeed, FrameTime
from director.card.event.model import EventKit, EventSessions, EventSpec
from director.card.event.new_year.lettering import FUSE_S
from director.card.event.new_year.timeline import FIREWORKS_S
from director.card.render_pool import RenderPool
from director.card.service import with_header
from director.clock import SystemClock
from director.now_playing_state import NpState
from director.remuxer import CardParams, Remuxer

SONG_EVERY_S = 20.0
SONGS = (("Slow Carousel", "Odd Meridian"), ("Paper Boats", "The Lanternists"), ("Half Past Summer", "Odd Meridian"))
PLAYER = "bench"


def artwork_of(i: int) -> Image.Image:
    art = Image.new("RGB", (640, 640), ("#efe3cc", "#163a4a", "#e8754a")[i])
    draw = ImageDraw.Draw(art)
    for k, colour in enumerate(("#0f5c63", "#f0b64b", "#d8e0d0", "#e8754a", "#163a4a")):
        draw.ellipse((k * 60, k * 60, 640 - k * 60, 640 - k * 60), fill=colour)
    return art


class _Player:
    """A player that moves on to its next song every SONG_EVERY_S."""

    def __init__(self) -> None:
        self._art = tuple(artwork_of(i) for i in range(len(SONGS)))

    def _now(self) -> int:
        return int(time.monotonic() / SONG_EVERY_S) % len(SONGS)

    def state(self, device_id: str) -> NpState:
        title, artist = SONGS[self._now()]
        return NpState(status="connected", play_state="playing", title=title, artist=artist,
                       artwork_hash=str(self._now()))

    def artwork(self, device_id: str) -> Image.Image:
        return self._art[self._now()]

    def name(self, device_id: str) -> str:
        return PLAYER

    def add_listener(self, listener: Any) -> Any:
        return lambda: None


class _FromMidnight(SystemClock):
    """The system clock, moved so that a picture drawn when it is made is seen `seconds` from a New Year's midnight."""

    def __init__(self, seconds: float, delay_s: float) -> None:
        midnight = datetime(2027, 1, 1, tzinfo=timezone.utc)
        self._start = midnight + timedelta(seconds=seconds - delay_s)
        self._began = self.monotonic()

    def now(self) -> datetime:
        return self._start + timedelta(seconds=self.monotonic() - self._began)


def new_year_phase(t: float) -> str:
    if t < -FUSE_S:
        return "countdown"
    if t < 0:
        return "last_ten"
    return "celebration" if t < FIREWORKS_S else "calm"


def phase(t: float, age: int | None) -> str:
    """What the show is doing at `t`."""
    if t < GATHER_FIRST_S:
        return "entrance"
    since, focus = (None, 0.0) if age is None else gather_at(t)
    if since is None:
        return "ambient"
    if not is_travelling(t):
        return "formed"
    return "gather" if since < 7 else "release"


def spread(values: Iterable[float]) -> dict[str, float]:
    ordered = sorted(values)
    return {"mean": round(statistics.mean(ordered), 1), "p95": round(ordered[int(len(ordered) * .95)], 1),
            "max": round(ordered[-1], 1)}


def summary(times: Iterable[FrameTime]) -> dict[str, Any]:
    kept = tuple(times)
    return {"n": len(kept), "wall_ms": spread(f.wall_ms for f in kept), "cpu_ms": spread(f.cpu_ms for f in kept)}


def _peak_rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1e6 if sys.platform == "darwin" else 1e3), 1)


def _cpu_s(who: int) -> float:
    used = resource.getrusage(who)
    return used.ru_utime + used.ru_stime


async def measure(spec: EventSpec, seconds: float, from_s: float = 0.0) -> dict[str, Any]:
    """`from_s` is where New Year starts, in seconds from midnight."""
    idle_rss, new_year = _peak_rss_mb(), spec.kind == "new_year"
    clock = _FromMidnight(from_s, spec.playback_delay_s) if new_year else SystemClock()
    shared = RenderPool(ThreadPoolExecutor(max_workers=2, thread_name_prefix="render"))
    kit = EventKit(live=_Player(), headed=lambda inner: with_header(inner, timezone.utc, clock=clock).with_clock(False),
                   sessions=EventSessions(), frame_pool=lambda: RenderPool(ThreadPoolExecutor(max_workers=1)),
                   size=CARD_SIZE_DEFAULT.w)
    feed = EventFeed("bench", spec, kit, clock, shared)
    began = time.perf_counter()
    try:
        with tempfile.TemporaryDirectory(prefix="event-bench-") as out:
            remuxer = Remuxer(out, "http://localhost/", clock=clock, card_feeds=lambda _: feed)
            await remuxer.start(CardParams("bench"))
            ready_s = time.perf_counter() - began
            try:
                await asyncio.sleep(max(0.0, seconds - ready_s))
                failed = remuxer.failed.result() if remuxer.failed.done() else None
            finally:
                await remuxer.stop()
    finally:
        shared.executor.shutdown(wait=True)
    ran, stats = time.perf_counter() - began, feed.stats()
    phases: dict[str, list[FrameTime]] = {}
    for frame in stats.times:
        phases.setdefault(new_year_phase(frame.t) if new_year else phase(frame.t, spec.age), []).append(frame)
    return {"seconds": round(ran, 1), "kind": spec.kind, "age": spec.age, "messages": len(spec.messages),
            "first_t": round(stats.times[0].t, 1) if stats.times else None,
            "frames": stats.frames, "late": stats.late,
            "late_pct": round(100 * stats.late / max(1, stats.frames + stats.late), 2), "failed": failed,
            "start_s": round(feed.start_s, 2), "ready_s": round(ready_s, 2), "all": summary(stats.times),
            "phases": {name: summary(times) for name, times in phases.items()},
            "rss_mb": {"idle": idle_rss, "peak": _peak_rss_mb()},
            "cpu_pct": {"director": round(100 * _cpu_s(resource.RUSAGE_SELF) / ran, 1),
                        "ffmpeg": round(100 * _cpu_s(resource.RUSAGE_CHILDREN) / ran, 1)}}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--name", default="Rowan")
    parser.add_argument("--age", type=int)
    parser.add_argument("--song", action="store_true", help=f"play a song, and another every {SONG_EVERY_S:.0f} s")
    parser.add_argument("--messages", type=int, default=0, metavar="N", help="show N messages in turn")
    parser.add_argument("--new-year", action="store_true", help="measure the New Year card")
    parser.add_argument("--from", dest="from_s", type=float, default=-15.0, metavar="S",
                        help="where New Year starts, in seconds from midnight (default -15)")
    args = parser.parse_args(argv)
    messages = tuple(f"Message {i + 1} of {args.messages}: the lanterns are out, and the cake is on its way."
                     for i in range(args.messages))
    spec = (EventSpec("", kind="new_year") if args.new_year
            else EventSpec(args.name, args.age, PLAYER if args.song else None, messages=messages))
    print(json.dumps(asyncio.run(measure(spec, args.seconds, args.from_s))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
