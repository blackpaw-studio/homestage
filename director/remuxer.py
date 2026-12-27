"""Remuxer: supervises ffmpeg turning the cam into plain fmp4 HLS.

Default: the copy remux proven on the HomeView:
video copied as-is, tagged hvc1, audio dropped, 2 s fmp4 segments in a rolling
list. With a crop, the square crop is re-encoded with libx264
for the 1088x1088 screen. ffmpeg follows the source's cookie 302 itself.

An info card has no URL: the director renders it (director.card.feed) and a feeder task
writes raw RGB frames to ffmpeg's stdin at ENCODE_FPS (15: the cached frame is re-sent at that rate at rest, and
30 fps measured about 60 points of one core dearer at idle), re-encoded like the crop path. The feeder keeps frames
flowing even when the card is unchanged, so the stall detector holds.

The composite path (`composite_argv`) re-encodes a camera's MJPEG (piped in on stdin by the
director, so HA's token never reaches ffmpeg) or a URL's video to the FRAME square, optionally with
the live panel: an RGBA overlay on its own pipe, whose panel box of the video is blurred and
clipped by the mask strip under the overlay, then the overlay laid on top.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from director.card import CARD_FPS, CARD_SIZE_DEFAULT, ENCODE_FPS
from director.card.layout import BG
from director.card.panel_layout import FROST_SIGMA, PH, PW, PX, PY
from director.card.panel_render import OVERLAY_SIZE
from director.clock import Clock, SystemClock
from director.config import CropConfig, SizeConfig
from director.ffmpeg_args import ffmpeg_input_args, is_rtsp
from director.ha_camera import CameraStreamFailed
from director.mjpeg import MjpegParts
from director.redact import redact_urls

_LOGGER = logging.getLogger(__name__)

PLAYLIST = "index.m3u8"
READY_SEGMENTS = 2
CARD_READY_SEGMENTS = 3  # a card's are shorter. Not a hold card's: it is wanted before the receiver runs dry
READY_TIMEOUT_S = 30.0
STALL_TIMEOUT_S = 20.0
POLL_S = 0.5
CATCH_UP_S = 1.0  # the most wall time a stalled card feeder makes up for by rewriting frames
CATCH_UP_LOG_S = 60.0  # a stall is logged at most this often
KILL_GRACE_S = 5.0

Spawn = Callable[..., Awaitable[Any]]


class RemuxStartFailed(Exception):
    pass


@dataclass(frozen=True)
class StreamParams:
    """A stream source to play, passed to every start (the evaluator picks it per activation)."""

    source_url: str
    crop: CropConfig | None


@dataclass(frozen=True)
class CardParams:
    """An info card to render and play; the remuxer gets its feed from `card_feeds`."""

    source_id: str


@dataclass(frozen=True)
class CompositeParams:
    """A stream re-encoded by the composite path: a camera entity's MJPEG or a URL, under the overlay
    whose frames come from `overlay_feeds`: the source's progress panel, or just the shared header."""

    source_id: str
    url: str | None
    camera_entity: str | None
    crop: CropConfig | None
    panel: bool  # the overlay carries a live panel: its box of the video is frosted (else only the header is laid on)


@dataclass(frozen=True)
class HoldParams:
    """The hold card, spliced in while a source reconnects (seamless switching); the remuxer gets its
    feed from `hold_feeds`, keyed by the label it shows."""

    label: str


RemuxParams = StreamParams | CardParams | CompositeParams | HoldParams


def describe_params(params: RemuxParams) -> str:
    """The kind of source and the codec the receiver gets, for the session-start log line."""
    match params:
        case CompositeParams():
            return "composite/h264"
        case CardParams():
            return "card/h264"
        case HoldParams():
            return "hold/h264"
        case StreamParams(crop=None):
            return "copy/hvc1"
        case StreamParams():
            return "reencode/h264"


class CardFeedLike(Protocol):
    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    def frame_bytes(self) -> bytes: ...


CardFeeds = Callable[[str], CardFeedLike]
# A camera entity's MJPEG as raw byte chunks (HaCamera.stream); opening it raises on failure.
CameraStreams = Callable[[str], AbstractAsyncContextManager[AsyncIterator[bytes]]]


SEGMENT_S = 2  # a camera or stream cuts a segment this often. One can arrive in bursts, so it needs the longer playlist
# A card is drawn at a steady rate. Players stay three segments behind live, so this sets how soon a change is seen.
CARD_SEGMENT_S = 1  # the splicer's TARGETDURATION until a camera or stream comes in


def _hls_out(segment_s: int) -> list[str]:
    return ["-f", "hls", "-hls_segment_type", "fmp4", "-hls_time", str(segment_s), "-hls_list_size", "6",
            "-hls_flags", "delete_segments", PLAYLIST]


def ffmpeg_argv(
    source_url: str,
    crop: CropConfig | None = None,
    output_size: SizeConfig | None = None,
    threads: int | None = None,
) -> list[str]:
    """Copy remux by default; with a crop, the spec's square re-encode. A null crop copies the
    full frame and ignores output_size.

    `threads` caps decoder, filter and encoder threads on the re-encode path only
    (uncapped, x264 and the HEVC decoder scale RAM with host cores).
    """
    in_threads = [] if threads is None or crop is None else ["-threads", str(threads)]
    head = ["ffmpeg", "-nostdin", "-loglevel", "warning", *ffmpeg_input_args(source_url),
            *in_threads, "-i", source_url, "-map", "0:v:0"]
    if crop is None:
        return [*head, "-an", "-c:v", "copy", "-tag:v", "hvc1", *_hls_out(SEGMENT_S)]
    if output_size is None:
        raise ValueError("output_size is required with crop")
    video_filter = f"crop={crop.w}:{crop.h}:{crop.x}:{crop.y},scale={output_size.w}:{output_size.h}"
    out_threads = [] if threads is None else ["-threads", str(threads), "-filter_threads", str(threads)]
    return [
        *head, "-vf", video_filter,
        "-c:v", "libx264", "-preset", "veryfast", *out_threads, "-b:v", "4M", "-maxrate", "5M", "-bufsize", "8M",
        "-g", "60", "-pix_fmt", "yuv420p", "-an",
        *_hls_out(SEGMENT_S),
    ]


def card_argv(size: SizeConfig, fps: int, threads: int | None = None) -> list[str]:
    """Raw RGB frames on stdin to the crop path's h264 HLS, at a low rate.

    `-g` is one segment of frames, so each starts on a keyframe. `-sc_threshold 0`: a keyframe at a scene cut
    would start the count again, and the segment it fell in would run up to half as long again. `zerolatency`
    drops x264's frame threads and lookahead, which at 2 fps would hold back ~19 s of
    output before the first segment. `-fpsprobesize 0` skips frame-rate estimation (the
    rate is given), which otherwise logs a warning at every start. The only protocol
    ffmpeg may open is the pipe.
    """
    out_threads = [] if threads is None else ["-threads", str(threads)]
    return [
        "ffmpeg", "-nostdin", "-loglevel", "warning", "-protocol_whitelist", "pipe", "-fpsprobesize", "0",
        "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", f"{size.w}x{size.h}", "-framerate", str(fps),
        "-i", "pipe:0", "-map", "0:v:0", "-an",
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage,zerolatency", *out_threads,
        "-b:v", "3M", "-maxrate", "4M", "-bufsize", "4M", "-g", str(CARD_SEGMENT_S * fps), "-sc_threshold", "0",
        "-pix_fmt", "yuv420p",
        *_hls_out(CARD_SEGMENT_S),
    ]


COMPOSITE_SIDE = OVERLAY_SIZE[0]  # the composite's output square: the panel is designed at this size
# ffmpeg reads a nominal 25 fps for a wallclock MJPEG pipe whatever the camera sends (B0 spike), so a
# camera is paced at a constant rate; a URL source's own rate is real, clamped to 2–30.
CAMERA_FPS = 5
# HA's camera stream sends a frame only when the picture changes, so a still camera goes quiet. Its
# last frame is sent to ffmpeg again this often, so segments keep coming and only a dead stream stalls.
CAMERA_KEEPALIVE_S = 1.0
URL_FPS = "'clip(source_fps,2,30)'"
_PIPE_IN = ["-protocol_whitelist", "pipe", "-use_wallclock_as_timestamps", "1"]


@dataclass(frozen=True)
class UrlIn:
    url: str


@dataclass(frozen=True)
class CameraIn:
    """A camera's MJPEG, piped to ffmpeg's stdin by the director."""


def _fill(crop: CropConfig, side: int) -> str:
    """The crop's square, scaled to the output square."""
    return f"crop={crop.w}:{crop.h}:{crop.x}:{crop.y},scale={side}:{side}"


def _fit(side: int) -> str:
    """No crop: the whole picture scaled to fit the output square with its aspect ratio kept (even sides,
    for yuv420p) and centred on the card background, so nothing is cut off. The header sits in the bar."""
    return (f"scale={side}:{side}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={side}:{side}:(ow-iw)/2:(oh-ih)/2:color=0x{BG[1:]}")


def composite_argv(video: UrlIn | CameraIn, crop: CropConfig | None, overlay_fd: int, overlay_fps: int,
                   threads: int | None = None, *, panel: bool) -> list[str]:
    """The composite re-encode: the video's crop scaled to the output square (else the whole picture, fitted
    with dark bars), under the overlay read from `overlay_fd` (the shared header, and a frosted panel
    when the source has one).

    `-force_key_frames` keeps 2 s segments at any rate (`-g 60` alone gives 12 s at 5 fps, past the
    stall rule). `-fpsprobesize 0`: the overlay's rate is given, so ffmpeg needn't estimate it.
    `-filter_complex_threads` caps the graph (`-filter_threads` only covers simple filtergraphs).

    Timestamps: the pipes carry none, so they are stamped on arrival (`-use_wallclock_as_timestamps`). An RTSP
    camera keeps its own: its RTP arrives in clumps over TCP, and arrival stamps gave a clump's frames one
    instant, so `fps` kept one and repeated it until the next clump (a 3-5 fps judder). ffmpeg starts each input's
    timeline at its own first packet either way (no -copyts), so wall stamps never shared a clock with the
    overlay; with the camera's, the overlay lands within the RTSP probe of its video instead of seconds off
    (tests/test_remuxer_rtsp.py). Other URLs (HLS) are still stamped on arrival.

    The frost (split, crop, blur and mask the panel's box of every frame) is built only with a `panel`: a
    header-only overlay's mask strip is transparent, so it would cost a third more CPU to blur nothing.
    """
    side = COMPOSITE_SIDE
    cap = [] if threads is None else ["-filter_complex_threads", str(threads)]
    if isinstance(video, UrlIn):
        in_threads = [] if threads is None else ["-threads", str(threads)]
        stamps = [] if is_rtsp(video.url) else ["-use_wallclock_as_timestamps", "1"]
        inputs = [*ffmpeg_input_args(video.url), *in_threads, *stamps, "-i", video.url]
        fps = URL_FPS
    else:
        inputs = [*_PIPE_IN, "-f", "mpjpeg", "-i", "pipe:0"]
        fps = str(CAMERA_FPS)
    video_chain = f"[0:v]{_fit(side) if crop is None else _fill(crop, side)},fps=fps={fps}"
    ow, oh = OVERLAY_SIZE
    inputs += [*_PIPE_IN, "-f", "rawvideo", "-pixel_format", "rgba", "-video_size", f"{ow}x{oh}",
               "-framerate", str(overlay_fps), "-fpsprobesize", "0", "-i", f"pipe:{overlay_fd}"]
    finish = "overlay=0:0:eof_action=endall,setpts=PTS-STARTPTS,format=yuv420p[out]"
    if panel:
        graph = (f"{video_chain},split=2[base][src];"
                 f"[src]crop={PW}:{PH}:{PX}:{PY},gblur=sigma={FROST_SIGMA}[blur];"
                 f"[1:v]split=2[o][m];[o]crop={side}:{side}:0:0[ov];[m]crop={PW}:{PH}:0:{side},alphaextract[mask];"
                 f"[blur][mask]alphamerge[frost];[base][frost]overlay={PX}:{PY}[b];[b][ov]{finish}")
    else:
        graph = f"{video_chain}[base];[1:v]crop={side}:{side}:0:0[ov];[base][ov]{finish}"
    out_threads = [] if threads is None else ["-threads", str(threads)]
    return [
        "ffmpeg", "-nostdin", "-loglevel", "warning", *cap, *inputs, "-filter_complex", graph,
        "-map", "[out]", "-an", "-c:v", "libx264", "-preset", "veryfast", *out_threads,
        "-b:v", "4M", "-maxrate", "5M", "-bufsize", "8M", "-g", "60", "-force_key_frames", "expr:gte(t,n_forced*2)",
        "-pix_fmt", "yuv420p", *_hls_out(SEGMENT_S),
    ]


async def _pipe_writer(fd: int) -> asyncio.StreamWriter:
    """An asyncio writer (with drain's flow control) for the write end of a pipe; it owns the fd."""
    loop = asyncio.get_running_loop()
    try:
        pipe = os.fdopen(fd, "wb", 0)
    except BaseException:
        os.close(fd)
        raise
    try:
        transport, protocol = await loop.connect_write_pipe(asyncio.streams.FlowControlMixin, pipe)
    except BaseException:
        pipe.close()
        raise
    return asyncio.StreamWriter(transport, protocol, None, loop)


async def _next_chunk(source: AsyncIterator[bytes]) -> bytes | None:
    """The next chunk, or None at the end of the stream."""
    try:
        return await anext(source)
    except StopAsyncIteration:
        return None


def listed_segments(out_dir: Path) -> tuple[str, ...]:
    """Media segment URIs in the current playlist (empty if none yet)."""
    try:
        text = (out_dir / PLAYLIST).read_text()
    except (OSError, UnicodeDecodeError):
        return ()
    return tuple(line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#"))


def empty_dir(out_dir: Path) -> None:
    """Remove the dir's contents but keep the dir (it may be a tmpfs mount)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for entry in out_dir.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink(missing_ok=True)


class Remuxer:
    def __init__(
        self,
        out_dir: str,
        base_url: str | Callable[[], str],
        spawn: Spawn = asyncio.create_subprocess_exec,
        clock: Clock | None = None,
        ready_segments: int = READY_SEGMENTS,
        ready_timeout_s: float = READY_TIMEOUT_S,
        stall_timeout_s: float = STALL_TIMEOUT_S,
        poll_s: float = POLL_S,
        kill_grace_s: float = KILL_GRACE_S,
        output_size: SizeConfig | None = None,
        threads: int | None = None,
        card_feeds: CardFeeds | None = None,
        card_size: SizeConfig = CARD_SIZE_DEFAULT,
        card_fps: int = ENCODE_FPS,
        idle_fps: int = CARD_FPS,
        overlay_feeds: CardFeeds | None = None,
        camera_streams: CameraStreams | None = None,
        hold_feeds: CardFeeds | None = None,
    ) -> None:
        self._hold_feeds = hold_feeds
        self._overlay_feeds = overlay_feeds
        self._camera_streams = camera_streams
        self._overlay: asyncio.StreamWriter | None = None
        self._camera: contextlib.AsyncExitStack | None = None
        self._output_size = output_size
        self._threads = threads
        self._card_feeds = card_feeds
        self._card_size = card_size
        self._card_fps = card_fps  # the encoder's rate for a card; the pace frames are checked at for an overlay
        self._idle_fps = idle_fps  # an overlay's rate when nothing moves
        self._catch_up_ticks = round(card_fps * CATCH_UP_S)
        self._caught_up_at = -CATCH_UP_LOG_S
        self._feed: CardFeedLike | None = None
        self._out_dir = Path(out_dir)
        # A callable is read at every start: the HLS address follows the receiver slot.
        self._base_url = base_url if callable(base_url) else (lambda: base_url)
        self._spawn = spawn
        self._clock = clock or SystemClock()
        self._ready_segments = ready_segments
        self._needed = ready_segments  # for the source being started
        self._ready_timeout_s = ready_timeout_s
        self._stall_timeout_s = stall_timeout_s
        self._poll_s = poll_s
        self._kill_grace_s = kill_grace_s
        self._proc: Any = None
        self._tasks: list[asyncio.Task] = []
        self.failed: asyncio.Future[str] = asyncio.get_running_loop().create_future()

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def start(self, params: RemuxParams) -> str:
        """Start ffmpeg on `params`' source; return the playlist URL once enough segments exist."""
        await self.stop()
        self._needed = CARD_READY_SEGMENTS if isinstance(params, CardParams) else self._ready_segments
        if isinstance(params, CompositeParams):
            return await self._start_composite(params)
        if isinstance(params, (CardParams, HoldParams)):
            key, feeds = ((params.source_id, self._card_feeds) if isinstance(params, CardParams)
                          else (params.label, self._hold_feeds))
            self._feed = await self._start_feed(key, feeds)
            argv, stdin = card_argv(self._card_size, self._card_fps, self._threads), asyncio.subprocess.PIPE
        else:
            argv = ffmpeg_argv(params.source_url, params.crop, self._output_size, self._threads)
            stdin = asyncio.subprocess.DEVNULL
        await self._spawn_ffmpeg(argv, stdin)
        if self._feed is not None:
            frame = self._card_size.w * self._card_size.h * 3
            self._tasks.append(asyncio.create_task(self._feed_frames(self._feed, self._proc.stdin, frame, steady=True)))
        return await self._ready()

    async def _start_composite(self, params: CompositeParams) -> str:
        """Open the camera (if any) and the overlay feed (if any) before ffmpeg, so a bad camera or a
        broken card is a start failure; then hand ffmpeg the overlay pipe's read end by its fd."""
        try:
            chunks = None if params.camera_entity is None else await self._open_camera(params.camera_entity)
            self._feed = await self._start_feed(params.source_id, self._overlay_feeds)
        except BaseException:
            await self.stop()
            raise
        video = CameraIn() if params.camera_entity is not None else UrlIn(params.url or "")
        stdin = asyncio.subprocess.PIPE if chunks is not None else asyncio.subprocess.DEVNULL
        read_fd, write_fd = os.pipe()
        try:
            argv = composite_argv(video, params.crop, read_fd, self._idle_fps, self._threads, panel=params.panel)
            await self._spawn_ffmpeg(argv, stdin, pass_fds=(read_fd,), on_fail=lambda: os.close(write_fd))
        finally:
            os.close(read_fd)  # the child has its own copy; the parent keeps only the write end
        try:
            self._overlay = await _pipe_writer(write_fd)
        except BaseException:
            await self.stop()
            raise
        frame = OVERLAY_SIZE[0] * OVERLAY_SIZE[1] * 4
        self._tasks.append(asyncio.create_task(self._feed_frames(self._feed, self._overlay, frame, steady=False)))
        if chunks is not None:
            self._tasks.append(asyncio.create_task(self._pump_camera(chunks, self._proc.stdin)))
        return await self._ready()

    async def _open_camera(self, entity_id: str) -> AsyncIterator[bytes]:
        if self._camera_streams is None:
            raise RemuxStartFailed("camera sources need Home Assistant, and none is configured")
        stack = contextlib.AsyncExitStack()
        try:
            chunks = await stack.enter_async_context(self._camera_streams(entity_id))
        except Exception as exc:
            await stack.aclose()
            # CameraStreamFailed's message names only the status, never the URL or token.
            reason = str(exc) if isinstance(exc, CameraStreamFailed) else f"camera stream: {type(exc).__name__}"
            raise RemuxStartFailed(reason) from None
        self._camera = stack
        return chunks

    async def _pump_camera(self, chunks: AsyncIterator[bytes], stdin: Any) -> None:
        """Copy the camera's MJPEG into ffmpeg's stdin a whole part at a time, sending the last part
        again every CAMERA_KEEPALIVE_S while no new one arrives. When the stream ends or breaks, stop
        writing but leave stdin open: the stall rule decides, as for any source that stops sending."""
        parts = MjpegParts()
        last: bytes | None = None
        source = aiter(chunks)
        read = asyncio.ensure_future(_next_chunk(source))
        due = self._clock.monotonic() + CAMERA_KEEPALIVE_S
        try:
            while True:
                timer = asyncio.ensure_future(self._clock.sleep(max(0.0, due - self._clock.monotonic())))
                try:
                    await asyncio.wait((read, timer), return_when=asyncio.FIRST_COMPLETED)
                finally:
                    timer.cancel()
                if read.done():
                    chunk = read.result()
                    if chunk is None:
                        _LOGGER.warning("camera stream ended")
                        return
                    read = asyncio.ensure_future(_next_chunk(source))
                    fresh = parts.feed(chunk)
                    if not fresh:
                        continue
                    last = fresh[-1]
                    for part in fresh:  # each write is one whole part, so nothing can split one
                        stdin.write(part)
                elif last is not None:
                    stdin.write(last)
                due = self._clock.monotonic() + CAMERA_KEEPALIVE_S
                await stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            return  # ffmpeg is gone; the monitor reports its exit
        except Exception as exc:
            _LOGGER.warning("camera stream broke: %s", type(exc).__name__)
        finally:
            read.cancel()

    async def _spawn_ffmpeg(self, argv: list[str], stdin: Any, pass_fds: tuple[int, ...] = (),
                            on_fail: Callable[[], None] | None = None) -> None:
        self.failed = asyncio.get_running_loop().create_future()
        extra = {"pass_fds": pass_fds} if pass_fds else {}
        try:
            empty_dir(self._out_dir)
            self._proc = await self._spawn(
                *argv,
                cwd=str(self._out_dir),
                stdin=stdin,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                **extra,
            )
        except BaseException:
            if on_fail is not None:
                on_fail()
            await self.stop()
            raise
        if getattr(self._proc, "stderr", None) is not None:
            self._tasks.append(asyncio.create_task(self._log_stderr(self._proc.stderr)))

    async def _ready(self) -> str:
        try:
            await self._wait_ready()
        except BaseException:
            await self.stop()
            raise
        self._tasks.append(asyncio.create_task(self._monitor()))
        _LOGGER.info("remux ready: %d segments", len(listed_segments(self._out_dir)))
        return f"{self._base_url().rstrip('/')}/{PLAYLIST}"

    async def _start_feed(self, source_id: str, feeds: CardFeeds | None) -> CardFeedLike:
        if feeds is None:
            raise RemuxStartFailed("card sources need a card renderer, and none is configured")
        feed: CardFeedLike | None = None
        try:
            feed = feeds(source_id)
            await feed.start()
        except Exception as exc:
            if feed is not None:
                await feed.stop()
            raise RemuxStartFailed(f"card feed failed to start: {type(exc).__name__}") from exc
        return feed

    async def _feed_frames(self, feed: CardFeedLike, stdin: Any, expected: int, *, steady: bool) -> None:
        """Hand ffmpeg the feed's latest frame (`expected` bytes), looking every 1/card_fps on a drift-free schedule.

        `steady`: a frame every look, as a rawvideo pipe at a fixed -framerate needs. Otherwise (the overlay pipe,
        whose frames are stamped when they arrive) a frame only when the feed has painted a new one, so a
        transition's steps all reach the encoder at the burst rate, and at least every 1/idle_fps, so segments keep
        coming when nothing moves. A feed signals a new frame by returning a new `bytes` object.
        """
        interval, keepalive = 1.0 / self._card_fps, 1.0 / self._idle_fps - 0.5 / self._card_fps
        next_at = self._clock.monotonic()
        written_at, last = -keepalive, None
        try:
            while True:
                frame = feed.frame_bytes()
                if len(frame) != expected:
                    self._fail_card(f"card frame is {len(frame)} bytes, expected {expected}")
                    return
                now = self._clock.monotonic()
                if steady or frame is not last or now - written_at >= keepalive:
                    stdin.write(frame)
                    await stdin.drain()
                    last, written_at = frame, now
                now = self._clock.monotonic()
                next_at += interval
                if steady and now - next_at >= interval:
                    # The loop stalled: a rawvideo pipe is timed by frame count, so a missed tick left unwritten
                    # would leave media time behind wall time for good. Rewrite the frame for each one, up to a cap.
                    owed = min(int((now - next_at) / interval), self._catch_up_ticks)
                    for _ in range(owed):
                        stdin.write(frame)
                        await stdin.drain()
                    self._note_catch_up(owed)
                    next_at += owed * interval
                    now = self._clock.monotonic()
                next_at = max(next_at, now - interval)  # past the cap, give up the rest rather than burst forever
                await self._clock.sleep(max(0.0, next_at - now))
        except (BrokenPipeError, ConnectionResetError):
            self._fail_card("ffmpeg closed its input pipe")
        except Exception as exc:
            self._fail_card(f"card feed failed: {type(exc).__name__}")

    def _note_catch_up(self, ticks: int) -> None:
        """Log a stall the feeder made up for, at most once a minute."""
        now = self._clock.monotonic()
        if now - self._caught_up_at >= CATCH_UP_LOG_S:
            self._caught_up_at = now
            _LOGGER.warning("card feed stalled: rewrote %d frame(s) to keep media time on wall time", ticks)

    def _fail_card(self, reason: str) -> None:
        self._fail(reason)
        if self.running:
            self._proc.kill()

    async def _wait_ready(self) -> None:
        deadline = self._clock.monotonic() + self._ready_timeout_s
        while True:
            if self._proc.returncode is not None:
                raise RemuxStartFailed(f"ffmpeg exited {self._proc.returncode} before the stream was ready")
            if len(listed_segments(self._out_dir)) >= self._needed:
                return
            if self._clock.monotonic() >= deadline:
                raise RemuxStartFailed(f"timed out after {self._ready_timeout_s:.0f} s waiting for segments")
            await self._clock.sleep(self._poll_s)

    async def _monitor(self) -> None:
        last = listed_segments(self._out_dir)
        last_change = self._clock.monotonic()
        while not self.failed.done():
            await self._clock.sleep(self._poll_s)
            if self._proc.returncode is not None:
                self._fail(f"ffmpeg exited {self._proc.returncode}")
                return
            current = listed_segments(self._out_dir)
            now = self._clock.monotonic()
            if current != last:
                last, last_change = current, now
            elif now - last_change >= self._stall_timeout_s:
                self._fail(f"no new segment for {self._stall_timeout_s:.0f} s")
                self._proc.kill()
                return

    def _fail(self, reason: str) -> None:
        if not self.failed.done():
            _LOGGER.warning("remux failed: %s", redact_urls(reason))
            self.failed.set_result(reason)

    @staticmethod
    async def _log_stderr(stream: asyncio.StreamReader) -> None:
        while line := await stream.readline():
            _LOGGER.warning("ffmpeg: %s", redact_urls(line.decode(errors="replace").rstrip())[:500])

    async def _wait_exit(self, timeout_s: float) -> bool:
        waiter = asyncio.create_task(self._proc.wait())
        timer = asyncio.create_task(self._clock.sleep(timeout_s))
        try:
            await asyncio.wait({waiter, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()
            waiter.cancel()
        return self._proc.returncode is not None

    async def stop(self) -> None:
        """TERM ffmpeg, KILL after a grace period, and empty the output dir."""
        tasks, self._tasks = self._tasks, []
        for task in tasks:
            task.cancel()
        current = asyncio.current_task()
        await asyncio.gather(*(t for t in tasks if t is not current), return_exceptions=True)
        proc = self._proc
        stdin = getattr(proc, "stdin", None)
        if stdin is not None and not stdin.is_closing():
            stdin.close()
        overlay, self._overlay = self._overlay, None
        if overlay is not None:
            overlay.close()
        camera, self._camera = self._camera, None
        if camera is not None:
            await camera.aclose()
        feed, self._feed = self._feed, None
        if feed is not None:
            await feed.stop()
        if proc is not None:
            if proc.returncode is None:
                proc.terminate()
                if not await self._wait_exit(self._kill_grace_s):
                    _LOGGER.warning("ffmpeg ignored TERM; killing")
                    proc.kill()
                    await proc.wait()
            self._proc = None
            empty_dir(self._out_dir)
        if not self.failed.done():
            self.failed.cancel()
