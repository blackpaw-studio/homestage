"""Remuxer: ffmpeg supervision with a fake process and fake clock."""

import asyncio
from datetime import datetime, timezone

import pytest

from director.config import CropConfig, SizeConfig
from director.remuxer import (
    CAMERA_FPS,
    CameraIn,
    CardParams,
    CompositeParams,
    HoldParams,
    READY_SEGMENTS,
    UrlIn,
    composite_argv,
    Remuxer,
    RemuxStartFailed,
    STALL_TIMEOUT_S,
    StreamParams,
    card_argv,
    ffmpeg_argv,
    describe_params,
    ffmpeg_input_args,
)
from tests.fakes import FakeClock, FakeSpawn, FakeStdin, settle

SRC = "https://cam.example.com/camera/index.m3u8"
PARAMS = StreamParams(SRC, None)
BASE = "http://192.168.1.10:8765"


@pytest.fixture
def clock():
    return FakeClock(datetime(2026, 6, 21, 23, 0, tzinfo=timezone.utc))


def remuxer(tmp_path, clock, spawn, **kw) -> Remuxer:
    kw = {"ready_timeout_s": 30, "stall_timeout_s": 20, "poll_s": 0.5, "kill_grace_s": 5, **kw}
    return Remuxer(str(tmp_path), BASE, spawn=spawn, clock=clock, **kw)


async def started(tmp_path, clock, spawn, params=PARAMS, **kw):
    rmx = remuxer(tmp_path, clock, spawn, **kw)
    task = asyncio.create_task(rmx.start(params))
    await settle()
    spawn.last.write_segments(READY_SEGMENTS)
    await clock.advance(1)
    return rmx, await task


async def test_argv_matches_spec_command_exactly(tmp_path, clock):
    spawn = FakeSpawn()
    rmx, _ = await started(tmp_path, clock, spawn)
    assert list(spawn.last.argv) == [
        "ffmpeg", "-nostdin", "-loglevel", "warning", "-protocol_whitelist", "http,https,tcp,tls,crypto", "-i", SRC,
        "-map", "0:v:0", "-an", "-c:v", "copy", "-tag:v", "hvc1",
        "-f", "hls", "-hls_segment_type", "fmp4", "-hls_time", "1", "-hls_list_size", "6",
        "-hls_flags", "delete_segments", "index.m3u8",
    ]
    assert spawn.kwargs[-1]["cwd"] == str(tmp_path)
    await rmx.stop()


async def test_start_resolves_only_after_the_ready_segments(tmp_path, clock):
    spawn = FakeSpawn()
    rmx = remuxer(tmp_path, clock, spawn)
    task = asyncio.create_task(rmx.start(PARAMS))
    await settle()
    await clock.advance(5)
    assert not task.done()
    spawn.last.write_segments(READY_SEGMENTS - 1)
    await clock.advance(1)
    assert not task.done()
    spawn.last.write_segments(1)
    await clock.advance(1)
    assert await task == f"{BASE}/index.m3u8"
    await rmx.stop()


async def test_exit_before_ready_is_start_failure_and_clears_dir(tmp_path, clock):
    spawn = FakeSpawn()
    rmx = remuxer(tmp_path, clock, spawn)
    task = asyncio.create_task(rmx.start(PARAMS))
    await settle()
    spawn.last.write_segments(1)
    spawn.last.exit(1)
    await clock.advance(1)
    with pytest.raises(RemuxStartFailed, match="exited"):
        await task
    assert list(tmp_path.iterdir()) == []


async def test_no_segments_within_ready_timeout_is_start_failure(tmp_path, clock):
    spawn = FakeSpawn()
    rmx = remuxer(tmp_path, clock, spawn)
    task = asyncio.create_task(rmx.start(PARAMS))
    await clock.advance(31)
    with pytest.raises(RemuxStartFailed, match="timed out"):
        await task
    assert spawn.last.returncode is not None


async def test_exit_after_ready_resolves_failed(tmp_path, clock):
    spawn = FakeSpawn()
    rmx, _ = await started(tmp_path, clock, spawn)
    assert not rmx.failed.done()
    spawn.last.exit(1)
    await clock.advance(1)
    assert "exited" in rmx.failed.result()
    await rmx.stop()


async def test_stall_resolves_failed_and_stops_ffmpeg(tmp_path, clock):
    spawn = FakeSpawn()
    rmx, _ = await started(tmp_path, clock, spawn)
    for _ in range(3):  # healthy: a new segment every 2 s
        spawn.last.write_segments(1)
        await clock.advance(2)
    spawn.last.write_segments(1)
    await clock.advance(19)  # last new segment seen < 20 s ago
    assert not rmx.failed.done()
    await clock.advance(1.5)
    assert "no new segment" in rmx.failed.result()
    assert spawn.last.returncode is not None
    await rmx.stop()


async def test_stop_terms_then_kills_after_grace_and_empties_dir(tmp_path, clock):
    spawn = FakeSpawn(ignore_term=True)
    rmx, _ = await started(tmp_path, clock, spawn)
    stopping = asyncio.create_task(rmx.stop())
    await clock.advance(4)
    assert spawn.last.signals == ["TERM"]
    assert not stopping.done()
    await clock.advance(2)
    await stopping
    assert spawn.last.signals == ["TERM", "KILL"]
    assert list(tmp_path.iterdir()) == []
    assert rmx.failed.cancelled()


async def test_restart_never_serves_stale_segments(tmp_path, clock):
    spawn = FakeSpawn()
    rmx, _ = await started(tmp_path, clock, spawn)
    (tmp_path / "leftover.m4s").write_bytes(b"old")  # e.g. from a crashed run
    spawn.last.exit(1)
    await clock.advance(1)
    task = asyncio.create_task(rmx.start(PARAMS))
    await settle()
    assert len(spawn.processes) == 2
    assert list(tmp_path.iterdir()) == []  # nothing old before ffmpeg writes
    spawn.last.write_segments(READY_SEGMENTS)
    await clock.advance(1)
    await task
    assert not rmx.failed.done()  # a fresh failure signal for the new run
    await rmx.stop()


async def test_stop_when_not_started_is_a_no_op(tmp_path, clock):
    await remuxer(tmp_path, clock, FakeSpawn()).stop()


def test_copy_argv_unchanged_without_crop():
    assert ffmpeg_argv(SRC) == [
        "ffmpeg", "-nostdin", "-loglevel", "warning", "-protocol_whitelist", "http,https,tcp,tls,crypto", "-i", SRC,
        "-map", "0:v:0", "-an", "-c:v", "copy", "-tag:v", "hvc1",
        "-f", "hls", "-hls_segment_type", "fmp4", "-hls_time", "1", "-hls_list_size", "6",
        "-hls_flags", "delete_segments", "index.m3u8",
    ]


async def test_crop_argv_is_the_spec_re_encode(tmp_path, clock):
    spawn = FakeSpawn()
    crop, size = CropConfig(x=1680, y=0, w=2160, h=2160), SizeConfig(w=1088, h=1088)
    rmx, _ = await started(tmp_path, clock, spawn, params=StreamParams(SRC, crop), output_size=size)
    assert list(spawn.last.argv) == [
        "ffmpeg", "-nostdin", "-loglevel", "warning", "-protocol_whitelist", "http,https,tcp,tls,crypto", "-i", SRC,
        "-map", "0:v:0",
        "-vf", "crop=2160:2160:1680:0,scale=1088:1088",
        "-c:v", "libx264", "-preset", "veryfast", "-b:v", "4M", "-maxrate", "5M", "-bufsize", "8M",
        "-g", "60", "-force_key_frames", "expr:gte(t,n_forced*1)", "-pix_fmt", "yuv420p", "-an",
        "-f", "hls", "-hls_segment_type", "fmp4", "-hls_time", "1", "-hls_list_size", "6",
        "-hls_flags", "delete_segments", "index.m3u8",
    ]
    await rmx.stop()


def test_threads_cap_decoder_filter_and_encoder_on_re_encode():
    crop, size = CropConfig(x=1680, y=0, w=2160, h=2160), SizeConfig(w=1088, h=1088)
    argv = ffmpeg_argv(SRC, crop, size, threads=2)
    i_input = argv.index("-i")
    assert argv[argv.index("-threads")] == "-threads" and argv.index("-threads") < i_input
    assert argv[i_input - 1] == "2"
    assert argv[argv.index("-filter_threads") + 1] == "2"
    assert argv.count("-threads") == 2
    assert argv.index("-threads", i_input) > argv.index("-c:v")


def test_threads_do_not_touch_copy_path():
    assert ffmpeg_argv(SRC, threads=2) == ffmpeg_argv(SRC)


def test_every_argv_restricts_ffmpeg_to_network_protocols():
    crop, size = CropConfig(x=0, y=0, w=100, h=100), SizeConfig(w=100, h=100)
    for argv in (ffmpeg_argv(SRC), ffmpeg_argv(SRC, crop, size)):
        i = argv.index("-protocol_whitelist")
        assert argv[i + 1] == "http,https,tcp,tls,crypto" and i < argv.index("-i")


async def test_each_start_builds_its_argv_from_the_params_it_is_given(tmp_path, clock):
    spawn = FakeSpawn()
    size = SizeConfig(w=1088, h=1088)
    rmx, _ = await started(tmp_path, clock, spawn, params=StreamParams(SRC, None), output_size=size)
    first = spawn.last.argv
    assert first[first.index("-c:v") + 1] == "copy"
    task = asyncio.create_task(rmx.start(StreamParams("rtsp://cam.lan/x", CropConfig(x=2, y=4, w=600, h=600))))
    await settle()
    spawn.last.write_segments(READY_SEGMENTS)
    await clock.advance(1)
    await task
    argv = spawn.last.argv
    assert argv != first
    assert argv[argv.index("-i") + 1] == "rtsp://cam.lan/x"
    assert argv[argv.index("-vf") + 1] == "crop=600:600:2:4,scale=1088:1088"
    await rmx.stop()


@pytest.mark.parametrize("url", ["rtsp://u:p@cam.lan:554/x", "RTSPS://cam.lan/x"])
def test_rtsp_input_uses_tcp_transport_before_the_input(url):
    for argv in (ffmpeg_argv(url), ffmpeg_argv(url, CropConfig(x=0, y=0, w=100, h=100), SizeConfig(w=100, h=100))):
        i = argv.index("-rtsp_transport")
        assert argv[i + 1] == "tcp" and i < argv.index("-i")
        assert argv[argv.index("-protocol_whitelist") + 1] == "http,https,tcp,tls,crypto"


@pytest.mark.parametrize("url", ["rtsp://u:p@cam.lan:554/x", "RTSPS://cam.lan/x"])
def test_a_silent_rtsp_peer_ends_ffmpeg_before_the_stall_rule(url):
    """A camera that stops sending without closing the connection: ffmpeg gives up on the socket itself, naming
    the timeout, rather than hanging until the stall rule kills it."""
    argv = ffmpeg_argv(url)
    i = argv.index("-timeout")
    assert i < argv.index("-i")
    assert 0 < int(argv[i + 1]) / 1_000_000 < STALL_TIMEOUT_S  # microseconds


@pytest.mark.parametrize("url", [SRC, "http://cam.lan/x.m3u8"])
def test_http_input_has_no_rtsp_options(url):
    assert "-rtsp_transport" not in ffmpeg_argv(url) and "-timeout" not in ffmpeg_argv(url)
    assert ffmpeg_input_args(url) == ["-protocol_whitelist", "http,https,tcp,tls,crypto"]


async def test_ffmpeg_stderr_lines_are_logged_without_source_credentials(caplog):
    stream = asyncio.StreamReader()
    stream.feed_data(b"Error opening http://user:pa55@cam.example/live.m3u8?token=SECRET: 403\n")
    stream.feed_eof()
    with caplog.at_level("WARNING", logger="director.remuxer"):
        await Remuxer._log_stderr(stream)
    assert "cam.example/live.m3u8" in caplog.text
    assert "pa55" not in caplog.text and "SECRET" not in caplog.text


async def test_long_url_in_stderr_is_redacted_before_the_line_is_truncated(caplog):
    stream = asyncio.StreamReader()
    stream.feed_data(("Error opening http://user:pa55@cam.example/" + "p/" * 400 + "x?token=SECRET\n").encode())
    stream.feed_eof()
    with caplog.at_level("WARNING", logger="director.remuxer"):
        await Remuxer._log_stderr(stream)
    assert "pa55" not in caplog.text and "SECRET" not in caplog.text


# ---- card sources ------------------------------------------------------------------------------

CARD = SizeConfig(w=16, h=8)
FRAME_BYTES = CARD.w * CARD.h * 3


class FakeFeed:
    def __init__(self, fail_start: Exception | None = None) -> None:
        self.started = self.stopped = 0
        self.fail_start = fail_start
        self.error: Exception | None = None
        self.size = FRAME_BYTES

    async def start(self) -> None:
        self.started += 1
        if self.fail_start is not None:
            raise self.fail_start

    async def stop(self) -> None:
        self.stopped += 1

    def frame_bytes(self) -> bytes:
        if self.error is not None:
            raise self.error
        return bytes(self.size)


def card_remuxer(tmp_path, clock, spawn, feed, **kw):
    feeds = []

    def card_feeds(source_id):
        feeds.append(source_id)
        return feed

    rmx = remuxer(tmp_path, clock, spawn, card_feeds=card_feeds, card_size=CARD, card_fps=2, **kw)
    return rmx, feeds


async def card_started(tmp_path, clock, spawn, feed, **kw):
    rmx, feeds = card_remuxer(tmp_path, clock, spawn, feed, **kw)
    task = asyncio.create_task(rmx.start(CardParams("delivery")))
    await settle()
    spawn.last.write_segments(READY_SEGMENTS)
    await clock.advance(1)
    return rmx, await task, feeds


def test_card_argv_is_raw_rgb_on_stdin_to_low_rate_h264_hls():
    assert card_argv(SizeConfig(w=1088, h=1088), 2, threads=2) == [
        "ffmpeg", "-nostdin", "-loglevel", "warning", "-protocol_whitelist", "pipe", "-fpsprobesize", "0",
        "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", "1088x1088", "-framerate", "2", "-i", "pipe:0",
        "-map", "0:v:0", "-an",
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage,zerolatency", "-threads", "2",
        "-b:v", "3M", "-maxrate", "4M", "-bufsize", "4M", "-g", "2", "-sc_threshold", "0",
        "-pix_fmt", "yuv420p",
        "-f", "hls", "-hls_segment_type", "fmp4", "-hls_time", "1", "-hls_list_size", "6",
        "-hls_flags", "delete_segments", "index.m3u8",
    ]
    assert "-threads" not in card_argv(SizeConfig(w=1088, h=1088), 2, threads=None)


async def test_a_card_start_spawns_card_argv_with_a_stdin_pipe_and_starts_the_feed(tmp_path, clock):
    spawn, feed = FakeSpawn(), FakeFeed()
    rmx, url, feeds = await card_started(tmp_path, clock, spawn, feed)
    assert url == f"{BASE}/index.m3u8" and feeds == ["delivery"] and feed.started == 1
    assert list(spawn.last.argv) == card_argv(CARD, 2, None)
    assert spawn.kwargs[-1]["stdin"] == asyncio.subprocess.PIPE
    await rmx.stop()


async def test_the_feeder_writes_whole_frames_at_the_frame_rate(tmp_path, clock):
    spawn, feed = FakeSpawn(), FakeFeed()
    rmx, _, _ = await card_started(tmp_path, clock, spawn, feed)
    stdin = spawn.last.stdin
    written = len(stdin.writes)
    await clock.advance(10)
    assert len(stdin.writes) - written == 20
    assert {len(w) for w in stdin.writes} == {FRAME_BYTES}
    await rmx.stop()


async def test_a_feed_error_resolves_failed_and_kills_ffmpeg(tmp_path, clock):
    spawn, feed = FakeSpawn(), FakeFeed()
    rmx, _, _ = await card_started(tmp_path, clock, spawn, feed)
    feed.error = RuntimeError("render broke")
    await clock.advance(1)
    assert rmx.failed.done() and "card feed failed" in rmx.failed.result()
    assert "KILL" in spawn.last.signals
    await rmx.stop()


async def test_a_wrong_sized_frame_resolves_failed(tmp_path, clock):
    spawn, feed = FakeSpawn(), FakeFeed()
    rmx, _, _ = await card_started(tmp_path, clock, spawn, feed)
    feed.size = FRAME_BYTES - 3
    await clock.advance(1)
    assert rmx.failed.done() and "frame" in rmx.failed.result()
    await rmx.stop()


async def test_a_broken_pipe_resolves_failed(tmp_path, clock):
    spawn, feed = FakeSpawn(), FakeFeed()
    rmx, _, _ = await card_started(tmp_path, clock, spawn, feed)
    spawn.last.stdin.broken = True
    await clock.advance(1)
    assert rmx.failed.done() and "pipe" in rmx.failed.result().lower()
    await rmx.stop()


async def test_stop_closes_stdin_cancels_the_feeder_and_stops_the_feed(tmp_path, clock):
    spawn, feed = FakeSpawn(), FakeFeed()
    rmx, _, _ = await card_started(tmp_path, clock, spawn, feed)
    stdin = spawn.last.stdin
    await rmx.stop()
    assert stdin.closed and feed.stopped == 1 and "TERM" in spawn.last.signals
    count = len(stdin.writes)
    await clock.advance(5)
    assert len(stdin.writes) == count
    assert list(tmp_path.iterdir()) == []


async def test_a_feed_that_fails_to_start_is_a_start_failure_without_spawning(tmp_path, clock):
    spawn, feed = FakeSpawn(), FakeFeed(fail_start=RuntimeError("no font"))
    rmx, _ = card_remuxer(tmp_path, clock, spawn, feed)
    with pytest.raises(RemuxStartFailed, match="card"):
        await rmx.start(CardParams("delivery"))
    assert spawn.processes == [] and feed.stopped == 1


async def test_a_card_without_a_feed_factory_is_a_start_failure(tmp_path, clock):
    spawn = FakeSpawn()
    with pytest.raises(RemuxStartFailed, match="card"):
        await remuxer(tmp_path, clock, spawn).start(CardParams("delivery"))
    assert spawn.processes == []


async def test_a_card_that_never_gets_ready_stops_its_feed(tmp_path, clock):
    spawn, feed = FakeSpawn(), FakeFeed()
    rmx, _ = card_remuxer(tmp_path, clock, spawn, feed)
    task = asyncio.create_task(rmx.start(CardParams("delivery")))
    await settle()
    await clock.advance(31)
    with pytest.raises(RemuxStartFailed):
        await task
    assert feed.stopped == 1 and spawn.last.stdin.closed


async def test_a_stream_after_a_card_spawns_without_stdin(tmp_path, clock):
    spawn, feed = FakeSpawn(), FakeFeed()
    rmx, _, _ = await card_started(tmp_path, clock, spawn, feed)
    task = asyncio.create_task(rmx.start(PARAMS))
    await settle()
    spawn.last.write_segments(READY_SEGMENTS)
    await clock.advance(1)
    await task
    assert feed.stopped == 1
    assert spawn.kwargs[-1]["stdin"] == asyncio.subprocess.DEVNULL
    await rmx.stop()


async def test_the_playlist_url_follows_a_base_url_callable(tmp_path, clock):
    spawn = FakeSpawn()
    base = {"url": "http://192.168.1.10:8765"}
    rmx = Remuxer(str(tmp_path), lambda: base["url"], spawn=spawn, clock=clock, ready_timeout_s=30, poll_s=0.5)
    base["url"] = "http://198.51.100.7:8765/"
    task = asyncio.create_task(rmx.start(PARAMS))
    await settle()
    spawn.last.write_segments(READY_SEGMENTS)
    await clock.advance(1)
    assert await task == "http://198.51.100.7:8765/index.m3u8"
    await rmx.stop()


# ---- the composite path: camera or URL video, with or without the panel overlay ----------------

COMPOSITE_OUT = [
    "-map", "[out]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-threads", "2",
    "-b:v", "4M", "-maxrate", "5M", "-bufsize", "8M", "-g", "60", "-force_key_frames", "expr:gte(t,n_forced*1)",
    "-pix_fmt", "yuv420p",
    "-f", "hls", "-hls_segment_type", "fmp4", "-hls_time", "1", "-hls_list_size", "6",
    "-hls_flags", "delete_segments", "index.m3u8",
]
HEAD = ["ffmpeg", "-nostdin", "-loglevel", "warning", "-filter_complex_threads", "2"]
CAMERA_INPUT = ["-protocol_whitelist", "pipe", "-use_wallclock_as_timestamps", "1", "-f", "mpjpeg", "-i", "pipe:0"]
OVERLAY_INPUT = ["-protocol_whitelist", "pipe", "-use_wallclock_as_timestamps", "1", "-f", "rawvideo",
                 "-pixel_format", "rgba", "-video_size", "1088x1442", "-framerate", "2", "-fpsprobesize", "0",
                 "-i", "pipe:7"]


SQUARE_CROP_CFG = CropConfig(x=200, y=0, w=1440, h=1440)
SQUARE_CROP = "crop=1440:1440:200:0,scale=1088:1088"  # an explicit crop: that square, scaled to the output
# No crop: the whole picture scaled to fit (even sides), centred on the card background (#0b0b0d).
FIT = ("scale=1088:1088:force_original_aspect_ratio=decrease:force_divisible_by=2,"
       "pad=1088:1088:(ow-iw)/2:(oh-ih)/2:color=0x0b0b0d")


def frost_graph(fit: str, fps: str) -> str:
    return (f"[0:v]{fit},fps=fps={fps},split=2[base][src];"
            "[src]crop=1008:354:40:694,gblur=sigma=28[blur];"
            "[1:v]split=2[o][m];[o]crop=1088:1088:0:0[ov];[m]crop=1008:354:0:1088,alphaextract[mask];"
            "[blur][mask]alphamerge[frost];[base][frost]overlay=40:694[b];"
            "[b][ov]overlay=0:0:eof_action=endall,setpts=PTS-STARTPTS,format=yuv420p[out]")


HEADER_ONLY_GRAPH_TAIL = (";[1:v]crop=1088:1088:0:0[ov];"
                          "[base][ov]overlay=0:0:eof_action=endall,setpts=PTS-STARTPTS,format=yuv420p[out]")


@pytest.mark.parametrize("video, crop", [(CameraIn(), None), (UrlIn("rtsp://cam.lan/x"), SQUARE_CROP_CFG)])
def test_a_header_only_overlay_has_no_frost_branch(video, crop):
    """Without a panel the mask strip is always transparent, so the blur would be computed for every frame
    and clipped away: the graph is the video under the header and nothing else."""
    graph = graph_of(video, crop, panel=False)
    for word in ("gblur", "alphamerge", "alphaextract", "split=2[base][src]"):
        assert word not in graph
    assert graph.endswith("[base]" + HEADER_ONLY_GRAPH_TAIL)


def test_a_panel_overlay_keeps_the_frost_branch():
    assert "gblur=sigma=28" in graph_of(CameraIn(), None, panel=True)


def test_camera_with_overlay_argv_is_the_locked_b0_command():
    assert CAMERA_FPS == 5
    assert composite_argv(CameraIn(), None, overlay_fd=7, overlay_fps=2, threads=2, panel=True) == [
        *HEAD, *CAMERA_INPUT, *OVERLAY_INPUT,
        "-filter_complex", frost_graph(FIT, "5"), *COMPOSITE_OUT]


def test_url_with_overlay_argv_keeps_the_network_whitelist_and_the_source_rate():
    crop = CropConfig(x=200, y=0, w=1440, h=1440)
    assert composite_argv(UrlIn("rtsp://cam.lan/x"), crop, overlay_fd=7, overlay_fps=2, threads=2, panel=True) == [
        *HEAD, "-protocol_whitelist", "http,https,tcp,tls,crypto", "-rtsp_transport", "tcp",
        "-timeout", "10000000", "-threads", "2", "-i", "rtsp://cam.lan/x", *OVERLAY_INPUT,
        "-filter_complex", frost_graph(SQUARE_CROP, "'clip(source_fps,2,30)'"), *COMPOSITE_OUT]


@pytest.mark.parametrize("url", ["rtsp://cam.lan/x", "RTSPS://cam.lan:7441/x"])
def test_an_rtsp_video_keeps_the_cameras_timestamps(url):
    """Arrival stamps on RTSP's bursts freeze and jump the picture (tests/test_remuxer_rtsp.py)."""
    argv = composite_argv(UrlIn(url), None, overlay_fd=7, overlay_fps=2, threads=2, panel=False)
    assert "-use_wallclock_as_timestamps" not in argv[:argv.index(url)]


def test_an_http_video_is_still_stamped_on_arrival():
    url = "https://cam.example.com/x.m3u8"
    argv = composite_argv(UrlIn(url), None, overlay_fd=7, overlay_fps=2, threads=2, panel=False)
    assert argv[argv.index(url) - 3:argv.index(url) + 1] == ["-use_wallclock_as_timestamps", "1", "-i", url]


def test_uncapped_threads_leave_every_thread_option_out():
    argv = composite_argv(CameraIn(), None, overlay_fd=7, overlay_fps=2, threads=None, panel=False)
    assert "-threads" not in argv and "-filter_complex_threads" not in argv


@pytest.mark.parametrize("video", [CameraIn(), UrlIn("https://cam.example.com/x.m3u8"), UrlIn("rtsp://cam.lan/x")])
@pytest.mark.parametrize("overlay_fd", [None, 7])
def test_every_composite_input_has_its_own_whitelist(video, overlay_fd):
    argv = composite_argv(video, None, overlay_fd=overlay_fd, overlay_fps=2, threads=2, panel=False)
    inputs = [i for i, a in enumerate(argv) if a == "-i"]
    previous = 0
    for i in inputs:
        whitelist = max(j for j, a in enumerate(argv[:i]) if a == "-protocol_whitelist")
        assert whitelist > previous, argv
        previous = i
    for i in inputs:
        if argv[i + 1].startswith("pipe:"):
            assert argv[max(j for j, a in enumerate(argv[:i]) if a == "-protocol_whitelist") + 1] == "pipe"


@pytest.mark.parametrize("overlay_fd", [None, 7])
def test_a_camera_argv_never_names_home_assistant_or_a_credential(overlay_fd):
    text = " ".join(composite_argv(CameraIn(), None, overlay_fd=overlay_fd, overlay_fps=2, threads=2, panel=False))
    for word in ("http", "Authorization", "Bearer", "camera_proxy", "-headers", "token"):
        assert word not in text


# ---- the composite path at runtime: the camera pump and the overlay pipe ------------------------

import gc  # noqa: E402
import os  # noqa: E402
import threading  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402

from director.card.panel_render import OVERLAY_SIZE  # noqa: E402
from director.ha_camera import CameraStreamFailed  # noqa: E402
from director.rules import StreamSource  # noqa: E402
from tests.fake_ha import TOKEN  # noqa: E402

OVERLAY_BYTES = OVERLAY_SIZE[0] * OVERLAY_SIZE[1] * 4
CAMERA = CompositeParams("printer", url=None, camera_entity="camera.printer", crop=None, panel=False)


def mjpeg_part(body: bytes) -> bytes:
    return b"--frameboundary\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n%s\r\n" % (len(body), body)


PART_ONE, PART_TWO = mjpeg_part(b"\xff\xd8one\xff\xd9"), mjpeg_part(b"\xff\xd8two\xff\xd9")
CHUNKS = (PART_ONE[:20], PART_ONE[20:] + PART_TWO[:9])  # one whole part, then half of the next


class FakeCameras:
    """Stands in for HaCamera.stream: the chunks, then whatever is queued (an exception is raised, as
    a read error would be), held open until `ended` is set before the start."""

    def __init__(self, chunks=CHUNKS, fail: Exception | None = None) -> None:
        self.chunks, self.fail = chunks, fail
        self.opened: list[str] = []
        self.closed = 0
        self.ended = asyncio.Event()
        self.queue: asyncio.Queue[bytes | BaseException] = asyncio.Queue()

    @asynccontextmanager
    async def __call__(self, entity_id: str):
        self.opened.append(entity_id)
        if self.fail is not None:
            raise self.fail
        try:
            yield self._chunks()
        finally:
            self.closed += 1

    async def _chunks(self):
        for chunk in self.chunks:
            yield chunk
        while not self.ended.is_set():
            item = await self.queue.get()
            if isinstance(item, BaseException):
                raise item
            yield item


class PipeReader:
    """The child's end of the overlay pipe, drained on a thread so the remuxer's writes never block."""

    def __init__(self, fd: int) -> None:
        self.data = bytearray()
        self.eof = threading.Event()
        self._fd = os.dup(fd)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            while chunk := os.read(self._fd, 1 << 20):
                self.data += chunk
        finally:
            os.close(self._fd)
            self.eof.set()


async def until(predicate, timeout_s: float = 5.0) -> None:
    """Real time: the overlay pipe is a real pipe, so its bytes move on the event loop's own IO."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not predicate():
        assert loop.time() < deadline, "timed out"
        await asyncio.sleep(0.005)


def composite_remuxer(tmp_path, clock, spawn, feed=None, cameras=None, **kw):
    feed = feed or overlay_feed()
    return Remuxer(str(tmp_path), BASE, spawn=spawn, clock=clock, ready_timeout_s=30, stall_timeout_s=20,
                   poll_s=0.5, kill_grace_s=5, card_fps=2, overlay_feeds=lambda source_id: feed,
                   camera_streams=cameras or FakeCameras(), **kw)


def overlay_feed() -> FakeFeed:
    feed = FakeFeed()
    feed.size = OVERLAY_BYTES
    return feed


async def composite_started(tmp_path, clock, spawn, params=CAMERA, **kw):
    """Started, with the child's end of the overlay pipe (if any) drained like ffmpeg would."""
    rmx = composite_remuxer(tmp_path, clock, spawn, **kw)
    task = asyncio.create_task(rmx.start(params))
    await settle()
    proc = spawn.last
    proc.reader = PipeReader(next(iter(proc.fds.values()))) if proc.fds else None
    proc.write_segments(READY_SEGMENTS)
    await clock.advance(1)
    return rmx, await task


async def test_a_camera_overlay_start_hands_ffmpeg_the_overlay_pipe_by_its_fd(tmp_path, clock):
    spawn = FakeSpawn()
    rmx, url = await composite_started(tmp_path, clock, spawn)
    (fd,) = spawn.kwargs[-1]["pass_fds"]
    assert list(spawn.last.argv) == composite_argv(CameraIn(), None, overlay_fd=fd, overlay_fps=2, threads=None, panel=False)
    assert spawn.kwargs[-1]["stdin"] == asyncio.subprocess.PIPE and url == f"{BASE}/index.m3u8"
    await rmx.stop()


def open_fds() -> int:
    """The process's open descriptors, after collecting garbage: an earlier test's unclosed file would otherwise be
    freed by a collection that happens to run between two readings, and the count would move on its own."""
    gc.collect()
    return len(os.listdir("/dev/fd"))


async def test_the_overlay_feeder_writes_whole_rgba_frames_and_stop_closes_the_pipe(tmp_path, clock):
    spawn = FakeSpawn()
    before = open_fds()
    rmx, _ = await composite_started(tmp_path, clock, spawn)
    reader = spawn.last.reader
    await clock.advance(1)
    await until(lambda: len(reader.data) >= 2 * OVERLAY_BYTES)
    await rmx.stop()
    await until(reader.eof.is_set)  # every write end is closed
    await until(lambda: open_fds() == before)  # and neither end of the pipe leaked in the parent
    assert len(reader.data) % OVERLAY_BYTES == 0 and len(reader.data) >= 2 * OVERLAY_BYTES


async def test_camera_parts_reach_ffmpeg_stdin_whole_and_unchanged(tmp_path, clock):
    spawn, cameras = FakeSpawn(), FakeCameras()
    rmx, _ = await composite_started(tmp_path, clock, spawn, cameras=cameras)
    assert spawn.last.stdin.writes[0] == PART_ONE and set(spawn.last.stdin.writes) == {PART_ONE}
    assert cameras.opened == ["camera.printer"]
    await rmx.stop()
    assert cameras.closed == 1 and spawn.last.stdin.closed


async def test_an_overlay_feed_error_fails_the_session_and_kills_ffmpeg(tmp_path, clock):
    spawn, feed = FakeSpawn(), overlay_feed()
    rmx, _ = await composite_started(tmp_path, clock, spawn, feed=feed)
    feed.error = RuntimeError("render broke")
    await clock.advance(1)
    await until(rmx.failed.done)
    assert "feed failed" in rmx.failed.result() and "KILL" in spawn.last.signals
    await rmx.stop()
    assert feed.stopped == 1


async def test_a_wrong_sized_overlay_frame_fails_the_session(tmp_path, clock):
    spawn, feed = FakeSpawn(), overlay_feed()
    rmx, _ = await composite_started(tmp_path, clock, spawn, feed=feed)
    feed.size = OVERLAY_BYTES - 4
    await clock.advance(1)
    await until(rmx.failed.done)
    assert "frame" in rmx.failed.result()
    await rmx.stop()


async def test_a_camera_stream_that_ends_leaves_stdin_open_for_the_stall_rule(tmp_path, clock):
    spawn, cameras = FakeSpawn(), FakeCameras()
    cameras.ended.set()
    rmx, _ = await composite_started(tmp_path, clock, spawn, cameras=cameras)
    assert not spawn.last.stdin.closed and not rmx.failed.done()
    await clock.advance(21)
    assert rmx.failed.result() == "no new segment for 20 s" and "KILL" in spawn.last.signals
    await rmx.stop()


async def test_a_still_camera_is_sent_again_every_second_and_never_trips_the_stall(tmp_path, clock):
    # HA sends a frame only when the picture changes: a still printer chamber sends one, then nothing.
    spawn = FakeSpawn()
    rmx, _ = await composite_started(tmp_path, clock, spawn, cameras=FakeCameras(chunks=(PART_ONE,)))
    proc = spawn.last
    for _ in range(25):  # 50 s; like ffmpeg, a new segment only while frames come in
        fed = len(proc.stdin.writes)
        await clock.advance(2)
        if len(proc.stdin.writes) > fed:
            proc.write_segments(1)
    assert not rmx.failed.done() and proc.returncode is None
    assert len(proc.stdin.writes) >= 50 and set(proc.stdin.writes) == {PART_ONE}
    await rmx.stop()


async def test_a_new_part_goes_out_whole_at_once_and_the_keepalive_then_repeats_it(tmp_path, clock):
    spawn, cameras = FakeSpawn(), FakeCameras(chunks=(PART_ONE,))
    rmx, _ = await composite_started(tmp_path, clock, spawn, cameras=cameras)
    writes = spawn.last.stdin.writes
    cameras.queue.put_nowait(PART_TWO[:9])
    await clock.advance(1)  # half a part is never written: the keepalive repeats the last whole one
    assert set(writes) == {PART_ONE}
    cameras.queue.put_nowait(PART_TWO[9:])
    await settle()
    assert writes[-1] == PART_TWO
    sent = len(writes)
    await clock.advance(0.5)
    assert len(writes) == sent  # a new part restarts the keepalive's second
    await clock.advance(0.5)
    assert writes[sent:] == [PART_TWO]
    await rmx.stop()


async def test_a_dead_camera_stream_stops_the_keepalive_and_the_stall_rule_ends_the_session(tmp_path, clock):
    spawn, cameras = FakeSpawn(), FakeCameras(chunks=(PART_ONE,))
    rmx, _ = await composite_started(tmp_path, clock, spawn, cameras=cameras)
    cameras.queue.put_nowait(asyncio.TimeoutError())  # HA's read timeout: no byte for a minute
    await settle()
    sent = len(spawn.last.stdin.writes)
    await clock.advance(21)
    assert len(spawn.last.stdin.writes) == sent
    assert rmx.failed.result() == "no new segment for 20 s" and "KILL" in spawn.last.signals
    await rmx.stop()


async def test_an_output_dir_that_cannot_be_emptied_closes_the_camera_the_feed_and_the_pipe(tmp_path, clock):
    out = tmp_path / "out"
    out.write_text("a file where the HLS dir should be")
    spawn, cameras, feed = FakeSpawn(), FakeCameras(), overlay_feed()
    before = open_fds()
    rmx = composite_remuxer(out, clock, spawn, feed=feed, cameras=cameras)
    with pytest.raises(OSError):
        await rmx.start(CAMERA)
    assert spawn.processes == [] and cameras.closed == 1 and feed.stopped == 1
    assert open_fds() == before


async def test_a_camera_stream_that_does_not_open_is_a_start_failure_without_spawning(tmp_path, clock, caplog):
    spawn, feed = FakeSpawn(), overlay_feed()
    cameras = FakeCameras(fail=CameraStreamFailed("camera stream: HTTP 401"))
    rmx = composite_remuxer(tmp_path, clock, spawn, feed=feed, cameras=cameras)
    with pytest.raises(RemuxStartFailed) as exc:
        await rmx.start(CAMERA)
    assert str(exc.value) == "camera stream: HTTP 401" and spawn.processes == [] and feed.started == 0
    assert TOKEN not in str(exc.value) and TOKEN not in caplog.text


async def test_a_url_overlay_reads_no_camera_and_has_no_stdin_pipe(tmp_path, clock):
    spawn, cameras = FakeSpawn(), FakeCameras()
    params = CompositeParams("cam", url="rtsp://cam.lan/x", camera_entity=None, crop=None, panel=False)
    rmx, _ = await composite_started(tmp_path, clock, spawn, params=params, cameras=cameras)
    (fd,) = spawn.kwargs[-1]["pass_fds"]
    assert list(spawn.last.argv) == composite_argv(UrlIn("rtsp://cam.lan/x"), None, fd, 2, None, panel=False)
    assert spawn.kwargs[-1]["stdin"] == asyncio.subprocess.DEVNULL and cameras.opened == []
    await rmx.stop()


@pytest.mark.parametrize("source", [
    StreamSource(id="cam", name="Cam", url="rtsp://cam.lan/x"),
    StreamSource(id="cam", name="Cam", url="rtsp://cam.lan/x", crop=CropConfig(x=2, y=4, w=600, h=600)),
    StreamSource(id="door", name="Door", camera_entity="camera.door"),
])
async def test_a_plain_source_always_gets_the_overlay_input_and_its_feed(tmp_path, clock, source):
    from director.runner import remux_params

    spawn, feed = FakeSpawn(), overlay_feed()
    rmx, _ = await composite_started(tmp_path, clock, spawn, params=remux_params(source), feed=feed)
    (fd,) = spawn.kwargs[-1]["pass_fds"]
    argv = list(spawn.last.argv)
    assert "rgba" in argv and f"pipe:{fd}" in argv  # the overlay input the header is drawn on
    assert "copy" not in argv and "libx264" in argv  # never the copy path
    assert feed.started == 1
    await rmx.stop()


async def test_ffmpeg_exiting_before_ready_closes_the_camera_and_the_overlay_pipe(tmp_path, clock):
    spawn, cameras, feed = FakeSpawn(), FakeCameras(), overlay_feed()
    rmx = composite_remuxer(tmp_path, clock, spawn, feed=feed, cameras=cameras)
    task = asyncio.create_task(rmx.start(CAMERA))
    await settle()
    (fd,) = spawn.kwargs[-1]["pass_fds"]
    reader = PipeReader(spawn.last.fds[fd])
    spawn.last.exit(1)
    await clock.advance(1)
    with pytest.raises(RemuxStartFailed):
        await task
    await until(reader.eof.is_set)
    assert cameras.closed == 1 and feed.stopped == 1


# ---- the hold card (seamless switching) ------------------------------------------------------


async def test_a_hold_start_renders_the_hold_card_through_card_argv(tmp_path, clock):
    from director.remuxer import HoldParams

    spawn, feed, labels = FakeSpawn(), FakeFeed(), []

    def hold_feeds(label):
        labels.append(label)
        return feed

    rmx = remuxer(tmp_path, clock, spawn, hold_feeds=hold_feeds, card_size=CARD, card_fps=2)
    task = asyncio.create_task(rmx.start(HoldParams("Harbor camera")))
    await settle()
    spawn.last.write_segments(READY_SEGMENTS)
    await clock.advance(1)
    assert await task == f"{BASE}/index.m3u8"
    assert labels == ["Harbor camera"] and feed.started == 1
    assert list(spawn.last.argv) == card_argv(CARD, 2, None)
    assert spawn.kwargs[-1]["stdin"] == asyncio.subprocess.PIPE
    await rmx.stop()
    assert feed.stopped == 1


async def test_a_hold_start_without_hold_feeds_fails_to_start(tmp_path, clock):
    from director.remuxer import HoldParams

    spawn = FakeSpawn()
    rmx = remuxer(tmp_path, clock, spawn)
    with pytest.raises(RemuxStartFailed):
        await rmx.start(HoldParams("Harbor camera"))
    assert spawn.processes == []


def graph_of(video, crop, panel: bool = False) -> str:
    argv = composite_argv(video, crop, overlay_fd=7, overlay_fps=2, threads=None, panel=panel)
    return argv[argv.index("-filter_complex") + 1]


@pytest.mark.parametrize("video", [CameraIn(), UrlIn("rtsp://cam.lan/x")])
def test_a_source_with_no_crop_is_scaled_to_fit_and_padded_never_cropped(video):
    video_graph = graph_of(video, None).split(";")[0]
    assert "force_original_aspect_ratio=decrease" in video_graph and "pad=1088:1088" in video_graph
    assert "crop" not in video_graph  # nothing of the picture is cut off
    assert "force_divisible_by=2" in video_graph  # even sides, for yuv420p
    assert "color=0x0b0b0d" in video_graph  # the card background, not pure black


@pytest.mark.parametrize("video", [CameraIn(), UrlIn("rtsp://cam.lan/x")])
def test_an_explicit_crop_still_fills_the_square_with_no_padding(video):
    video_graph = graph_of(video, CropConfig(x=200, y=0, w=1440, h=1440)).split(";")[0]
    assert video_graph.startswith("[0:v]crop=1440:1440:200:0,scale=1088:1088,fps=")
    assert "pad" not in video_graph and "force_original_aspect_ratio" not in video_graph


class Painting:
    """A feed whose frame is a new object only when `paint()` is called, as a real feed's is."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._frame = bytes(size)

    def paint(self) -> None:
        self._frame = bytes(self._size)

    def frame_bytes(self) -> bytes:
        return self._frame


async def written_in(tmp_path, clock, feed, seconds: float, *, steady: bool, painted_every: float | None = None) -> int:
    """How many frames the feeder writes in `seconds` at an encode rate of 15 and an idle rate of 2."""
    stdin = FakeStdin()
    rmx = remuxer(tmp_path, clock, FakeSpawn(), card_fps=15, idle_fps=2)
    task = asyncio.create_task(rmx._feed_frames(feed, stdin, FRAME_BYTES, steady=steady))
    elapsed = 0.0
    while elapsed < seconds:
        step = painted_every or seconds
        await clock.advance(min(step, seconds - elapsed))
        elapsed += step
        if painted_every:
            feed.paint()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    return len(stdin.writes)


async def test_a_card_encoder_gets_a_frame_every_tick_at_the_encode_rate(tmp_path, clock):
    count = await written_in(tmp_path, clock, Painting(FRAME_BYTES), 2.0, steady=True)
    assert 29 <= count <= 31  # 15 per second: the encoder's fixed -framerate


async def test_an_overlay_that_is_not_changing_is_refreshed_only_at_the_idle_rate(tmp_path, clock):
    count = await written_in(tmp_path, clock, Painting(FRAME_BYTES), 4.0, steady=False)
    assert 7 <= count <= 10  # about 2 per second so segments keep coming, not 15


async def test_an_overlay_that_is_changing_gets_every_new_frame_at_the_encode_rate(tmp_path, clock):
    count = await written_in(tmp_path, clock, Painting(FRAME_BYTES), 1.0, steady=False, painted_every=1 / 15)
    assert count >= 13  # a transition's steps all reach the encoder


class StallingStdin(FakeStdin):
    """A pipe whose first drain after `at` writes blocks for `stall_s` of fake time, as a blocked event loop would."""

    def __init__(self, clock, at: int, stall_s: float) -> None:
        super().__init__()
        self._clock, self._at, self._stall_s = clock, at, stall_s

    async def drain(self) -> None:
        if len(self.writes) == self._at:
            await self._clock.sleep(self._stall_s)


async def test_a_stalled_card_feeder_makes_up_the_frames_so_media_time_tracks_wall_time(tmp_path, clock):
    stdin = StallingStdin(clock, at=10, stall_s=0.35)
    rmx = remuxer(tmp_path, clock, FakeSpawn(), card_fps=10, idle_fps=2)
    task = asyncio.create_task(rmx._feed_frames(Painting(FRAME_BYTES), stdin, FRAME_BYTES, steady=True))
    await clock.advance(5.0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert 50 <= len(stdin.writes) <= 51  # 5 s at 10 fps: none of the stalled ticks is lost  # the encoder has seen as much time as the wall clock has


async def test_a_stall_is_logged_at_most_once_a_minute(tmp_path, clock, caplog):
    stdin = StallingStdin(clock, at=10, stall_s=0.35)
    rmx = remuxer(tmp_path, clock, FakeSpawn(), card_fps=10, idle_fps=2)
    with caplog.at_level("WARNING", logger="director.remuxer"):
        rmx._note_catch_up(3)
        await clock.advance(30)
        rmx._note_catch_up(4)
        assert len([r for r in caplog.records if "stalled" in r.message]) == 1
        await clock.advance(31)
        rmx._note_catch_up(2)
        assert len([r for r in caplog.records if "stalled" in r.message]) == 2


async def test_a_stall_longer_than_the_cap_is_not_made_up_with_a_burst_of_frames(tmp_path, clock):
    stdin = StallingStdin(clock, at=10, stall_s=5.0)
    rmx = remuxer(tmp_path, clock, FakeSpawn(), card_fps=10, idle_fps=2)
    task = asyncio.create_task(rmx._feed_frames(Painting(FRAME_BYTES), stdin, FRAME_BYTES, steady=True))
    await clock.advance(5.5)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert len(stdin.writes) <= 5.5 * 10 - 40  # about a second's worth was owed back, not all five


def test_describe_params_names_the_kind_and_codec_the_receiver_is_sent():
    assert describe_params(CompositeParams("s", "http://x/", None, None, False)) == "composite/h264"
    assert describe_params(CardParams("c")) == "card/h264"
    assert describe_params(HoldParams("h")) == "hold/h264"
    assert describe_params(StreamParams("http://x/", None)) == "copy/hvc1"
    crop = CropConfig(x=0, y=0, w=10, h=10)
    assert describe_params(StreamParams("http://x/", crop)) == "reencode/h264"
