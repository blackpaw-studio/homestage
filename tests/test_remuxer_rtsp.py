"""The composite path on a bursty RTSP camera: real ffmpeg, a local RTSP server, and the real Remuxer.

A camera's RTSP over TCP arrives in bursts. The output must still show the camera's frames in order, each once
(the output rate is the source's), and the overlay must land on the video it was painted alongside.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import pytest

from director.card.panel_render import OVERLAY_SIZE
from director.remuxer import COMPOSITE_SIDE, CompositeParams, Remuxer, listed_segments
from tests.rtsp_fixture import MARKER_ROWS, SOURCE_FPS, BurstyRtspServer, encode_rtp, read_frames, snapshot_hls

# ~10 s of real ffmpeg on an M4 Pro (encode, RTSP probe, three segments, a few seconds more, decode); more under load.
RTSP_BUDGET_S = 60
pytestmark = [
    pytest.mark.slow,
    pytest.mark.timeout(RTSP_BUDGET_S),
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs a real ffmpeg"),
]

STREAM_S = 14  # past the probe, the ready segments and the frames read after them
BURST_S = (0.1, 0.3)  # RTSP over TCP from a camera arrives in clumps this far apart
B_FRAMES = 3  # cameras send B-frames: decode order differs from display order
MARK_AFTER_S = 0.5  # the overlay's marker is painted this long after the stream is ready
# The output is read once it lists this many segments (6 s, all ffmpeg lists): past the marker by more than OVERLAY_SYNC_S however
# far a loaded host's encoder trails, since the wait is in output time, not wall time.
CAPTURE_SEGMENTS = 6
CAPTURE_TIMEOUT_S = 30
# The output rate is clip(source_fps,2,30) = the source's 30 fps, so a correct timeline shows every camera frame once.
# A frame may stand for up to 3 output frames (100 ms) when a burst arrives late; the reported judder held ~9.
MAX_REPEAT = 3
# The overlay is stamped on arrival and the video by the camera; each input starts its own timeline when ffmpeg
# opens it. The video it lands on may trail the paint by the RTSP open and probe, not by seconds (main: ~4 s).
OVERLAY_SYNC_S = 1.5


class MarkerFeed:
    """A transparent overlay that paints its top MARKER_ROWS opaque white from loop time `at` on, as the director's
    feeds do: a new `bytes` object when the picture changes."""

    def __init__(self) -> None:
        w, h = OVERLAY_SIZE
        self._blank = bytes(w * h * 4)
        self._marked = b"\xff" * (w * MARKER_ROWS * 4) + bytes(w * (h - MARKER_ROWS) * 4)
        self.at = float("inf")

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    def frame_bytes(self) -> bytes:
        return self._marked if asyncio.get_running_loop().time() >= self.at else self._blank


async def segments(out: Path, count: int) -> None:
    while len(listed_segments(out)) < count:
        await asyncio.sleep(0.1)


def longest_repeat(counters: list[int]) -> int:
    runs, run = [1], 1
    for prev, cur in zip(counters, counters[1:]):
        run = run + 1 if cur == prev else 1
        runs.append(run)
    return max(runs)


async def test_a_bursty_rtsp_camera_plays_every_frame_once_in_order_under_a_synced_overlay(tmp_path):
    stream = await encode_rtp(STREAM_S, B_FRAMES)
    server, feed = BurstyRtspServer(stream, BURST_S), MarkerFeed()
    out = tmp_path / "out"
    async with server as url:
        remuxer = Remuxer(str(out), "http://director", overlay_feeds=lambda _: feed, threads=2)
        try:
            await remuxer.start(CompositeParams("cam", url, None, None, panel=False))
            loop = asyncio.get_running_loop()
            feed.at = loop.time() + MARK_AFTER_S
            due = (feed.at - server.played_at) * SOURCE_FPS  # the camera frame being sent when the marker was painted
            await asyncio.wait_for(segments(out, CAPTURE_SEGMENTS), CAPTURE_TIMEOUT_S)
            playlist = snapshot_hls(out, tmp_path / "snapshot")
        finally:
            await remuxer.stop()
    frames = read_frames(playlist, COMPOSITE_SIDE)
    counters = [f.counter for f in frames]

    assert len(frames) >= 4 * SOURCE_FPS
    assert all(cur >= prev for prev, cur in zip(counters, counters[1:])), f"the picture went back: {counters}"
    assert longest_repeat(counters) <= MAX_REPEAT, f"the picture froze: {counters}"
    marked = next((f.counter for f in frames if f.marked), None)
    assert marked is not None, f"the overlay's marker never reached the output (painted at frame {due:.0f}): {counters}"
    assert abs(marked - due) / SOURCE_FPS <= OVERLAY_SYNC_S, f"marker on frame {marked}, painted at frame {due:.0f}"
