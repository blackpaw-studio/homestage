"""Frame grabber, JPEG size parsing and the single-flight snapshot cache."""

import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest

from director.snapshot import (
    FrameGrabber,
    GrabFailed,
    GrabTimeout,
    Snapshot,
    SnapshotCache,
    grab_argv,
    jpeg_size,
)
from tests.fakes import FakeClock, settle

JPEG = (Path(__file__).parent / "fixtures" / "frame_320x180.jpg").read_bytes()
URL = "https://cam.example/index.m3u8"
T0 = datetime(2026, 6, 21, 12, 0, tzinfo=timezone.utc)


# ---- jpeg_size -----------------------------------------------------------------

def test_jpeg_size_reads_the_frame_header():
    assert tuple(jpeg_size(JPEG)) == (320, 180)


@pytest.mark.parametrize("data", [b"", b"not a jpeg", b"\xff\xd8", b"\xff\xd8\xff\xe0\x00\x02", JPEG[:20]])
def test_jpeg_size_rejects_garbage(data):
    with pytest.raises(ValueError):
        jpeg_size(data)


# ---- FrameGrabber -------------------------------------------------------------

class GrabProc:
    def __init__(self, stdout: bytes = JPEG, code: int = 0, hang: bool = False) -> None:
        self._stdout, self._code, self._hang = stdout, code, hang
        self.returncode: int | None = None
        self.killed = False
        self._done = asyncio.get_running_loop().create_future()
        if not hang:
            self.returncode = code
            self._done.set_result(None)

    async def communicate(self):
        await asyncio.shield(self._done)
        return self._stdout, b"boom\n"

    def kill(self):
        self.killed = True
        self.returncode = -9
        if not self._done.done():
            self._done.set_result(None)

    async def wait(self):
        await asyncio.shield(self._done)
        return self.returncode


class GrabSpawn:
    def __init__(self, *procs) -> None:
        self.procs = list(procs)
        self.argvs: list[tuple] = []

    async def __call__(self, *argv, **kwargs):
        self.argvs.append(argv)
        return self.procs.pop(0)


async def test_grabber_returns_the_jpeg_and_runs_a_locked_down_ffmpeg():
    spawn = GrabSpawn(GrabProc())
    snap = await FrameGrabber(spawn, FakeClock(T0)).grab(URL)
    assert snap == Snapshot(JPEG, jpeg_size(JPEG))
    argv = spawn.argvs[0]
    assert argv == tuple(grab_argv(URL))
    assert argv[argv.index("-protocol_whitelist") + 1] == "http,https,tcp,tls,crypto"
    assert argv[argv.index("-threads") + 1] == "1"
    assert argv[argv.index("-i") + 1] == URL and "-nostdin" in argv


def test_grab_of_an_rtsps_source_uses_the_shared_input_args():
    from director.ffmpeg_args import ffmpeg_input_args

    url = "rtsps://u:p@cam.lan/x"
    argv = grab_argv(url)
    i = argv.index("-i")
    head = ffmpeg_input_args(url)
    assert head[head.index("-rtsp_transport") + 1] == "tcp"
    assert all(arg in argv[:i] for arg in head)
    assert argv[i + 1] == url


async def test_grabber_times_out_and_kills_ffmpeg():
    clock = FakeClock(T0)
    proc = GrabProc(hang=True)
    task = asyncio.create_task(FrameGrabber(GrabSpawn(proc), clock, timeout_s=15).grab(URL))
    await settle()
    await clock.advance(14)
    assert not task.done() and not proc.killed
    await clock.advance(2)
    with pytest.raises(GrabTimeout):
        await task
    assert proc.killed


@pytest.mark.parametrize("proc", [lambda: GrabProc(code=1), lambda: GrabProc(stdout=b""),
                                  lambda: GrabProc(stdout=b"junk")])
async def test_grabber_failure_modes_raise_grab_failed(proc):
    with pytest.raises(GrabFailed) as exc:
        await FrameGrabber(GrabSpawn(proc()), FakeClock(T0)).grab(URL)
    assert URL not in str(exc.value)  # the URL may carry credentials


async def test_grabber_spawn_error_is_a_grab_failure():
    async def broken(*argv, **kw):
        raise FileNotFoundError("ffmpeg")

    with pytest.raises(GrabFailed):
        await FrameGrabber(broken, FakeClock(T0)).grab(URL)


# ---- SnapshotCache -------------------------------------------------------------

class FakeGrabber:
    def __init__(self, size=(320, 180)) -> None:
        self.calls: list[str] = []
        self.size = size
        self.gate: asyncio.Future | None = None
        self.error: Exception | None = None

    async def grab(self, url: str) -> Snapshot:
        self.calls.append(url)
        if self.gate is not None:
            await self.gate
        if self.error is not None:
            raise self.error
        return Snapshot(b"jpeg-%d" % len(self.calls), self.size)


def cache_with(grabber=None, ttl=30.0):
    clock = FakeClock(T0)
    grabber = grabber or FakeGrabber()
    return SnapshotCache(grabber, clock, ttl_s=ttl), grabber, clock


async def test_concurrent_requests_share_one_grab():
    cache, grabber, _ = cache_with()
    grabber.gate = asyncio.get_running_loop().create_future()
    tasks = [asyncio.create_task(cache.get(URL)) for _ in range(3)]
    await settle()
    grabber.gate.set_result(None)
    results = await asyncio.gather(*tasks)
    assert len(grabber.calls) == 1
    assert len({r.jpeg for r in results}) == 1


async def test_cache_serves_until_the_ttl_then_regrabs():
    cache, grabber, clock = cache_with()
    first = await cache.get(URL)
    await clock.advance(29)
    assert await cache.get(URL) == first and len(grabber.calls) == 1
    await clock.advance(2)
    assert (await cache.get(URL)).jpeg != first.jpeg and len(grabber.calls) == 2


async def test_failures_are_not_cached():
    cache, grabber, _ = cache_with()
    grabber.error = GrabFailed("nope")
    with pytest.raises(GrabFailed):
        await cache.get(URL)
    grabber.error = None
    await cache.get(URL)
    assert len(grabber.calls) == 2


async def test_failure_reaches_every_concurrent_waiter_once():
    cache, grabber, _ = cache_with()
    grabber.gate = asyncio.get_running_loop().create_future()
    grabber.error = GrabTimeout("slow")
    tasks = [asyncio.create_task(cache.get(URL)) for _ in range(2)]
    await settle()
    grabber.gate.set_result(None)
    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert all(isinstance(r, GrabTimeout) for r in results) and len(grabber.calls) == 1


async def test_a_cancelled_requester_does_not_cancel_the_shared_grab():
    cache, grabber, _ = cache_with()
    grabber.gate = asyncio.get_running_loop().create_future()
    first = asyncio.create_task(cache.get(URL))
    second = asyncio.create_task(cache.get(URL))
    await settle()
    first.cancel()
    await settle()
    grabber.gate.set_result(None)
    assert (await second).size == (320, 180) and len(grabber.calls) == 1


async def test_a_different_url_misses_the_cache():
    cache, grabber, _ = cache_with()
    await cache.get(URL)
    await cache.get(URL + "?other")
    assert len(grabber.calls) == 2


async def test_frame_size_memo_outlives_the_ttl_and_avoids_a_probe():
    cache, grabber, clock = cache_with()
    assert cache.known_frame_size(URL) is None
    await cache.get(URL)
    await clock.advance(3600)
    assert tuple(cache.known_frame_size(URL)) == (320, 180)
    assert tuple(await cache.frame_size(URL)) == (320, 180)
    assert len(grabber.calls) == 1


async def test_frame_size_probes_once_when_unknown():
    cache, grabber, _ = cache_with(FakeGrabber(size=(2560, 1440)))
    assert tuple(await cache.frame_size(URL)) == (2560, 1440)
    assert len(grabber.calls) == 1


async def test_ffmpeg_stderr_is_logged_without_source_credentials(caplog):
    class LeakyProc(GrabProc):
        async def communicate(self):
            await super().communicate()
            return b"", b"Error opening http://user:pa55@cam.example/live.m3u8?token=SECRET: Forbidden\n"

    with caplog.at_level("WARNING", logger="director.snapshot"):
        with pytest.raises(GrabFailed):
            await FrameGrabber(GrabSpawn(LeakyProc(code=1)), FakeClock(T0)).grab(URL)
    assert "cam.example/live.m3u8" in caplog.text
    assert "pa55" not in caplog.text and "SECRET" not in caplog.text


async def test_long_url_in_stderr_is_redacted_before_it_is_truncated(caplog):
    long_url = "http://user:pa55@cam.example/" + "p/" * 200 + "live.m3u8?token=SECRET"

    class LongProc(GrabProc):
        async def communicate(self):
            await super().communicate()
            return b"", f"Error opening {long_url}: Forbidden\n".encode()

    with caplog.at_level("WARNING", logger="director.snapshot"):
        with pytest.raises(GrabFailed):
            await FrameGrabber(GrabSpawn(LongProc(code=1)), FakeClock(T0)).grab(URL)
    assert "pa55" not in caplog.text and "SECRET" not in caplog.text


async def test_grabs_of_different_urls_run_one_ffmpeg_at_a_time():
    def finish(proc: GrabProc) -> None:
        proc.returncode = 0
        proc._done.set_result(None)

    procs = [GrabProc(hang=True), GrabProc(hang=True)]
    spawn = GrabSpawn(*procs)
    clock = FakeClock(T0)
    cache = SnapshotCache(FrameGrabber(spawn, clock), clock)
    other = "rtsp://cam2.example/live"
    tasks = [asyncio.create_task(cache.get(URL)), asyncio.create_task(cache.get(other)),
             asyncio.create_task(cache.get(other))]
    await settle()
    assert len(spawn.argvs) == 1
    finish(procs[0])
    await settle()
    assert len(spawn.argvs) == 2  # the second URL's grab starts only after the first ffmpeg exits
    finish(procs[1])
    results = await asyncio.gather(*tasks)
    assert [r.size for r in results] == [(320, 180)] * 3
    assert len(spawn.argvs) == 2  # the two waiters on the second URL still shared one grab
