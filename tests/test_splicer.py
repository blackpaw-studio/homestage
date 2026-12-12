"""The splicer shell: real files on tmp_path, hand-written source playlists, a fake clock. No ffmpeg."""

import asyncio
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from director.splicer import RealFs, SpliceError, Splicer
from tests.fakes import FakeClock, settle

POLL_S = 0.5


def write_source(src_dir: Path, first: int, count: int) -> None:
    """What an ffmpeg pipeline leaves in its dir: init, segments, and a playlist of the last 6."""
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "init.mp4").write_bytes(b"init-" + src_dir.name.encode())
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", "#EXT-X-TARGETDURATION:2", f"#EXT-X-MEDIA-SEQUENCE:{first}",
             '#EXT-X-MAP:URI="init.mp4"']
    for i in range(first, first + count):
        (src_dir / f"index{i}.m4s").write_bytes(f"{src_dir.name}-{i}".encode())
        lines += ["#EXTINF:2.000000,", f"index{i}.m4s"]
    (src_dir / "index.m3u8").write_text("\n".join(lines) + "\n")


def listed(root: Path) -> list[str]:
    return [line for line in (root / "index.m3u8").read_text().splitlines() if line and not line.startswith("#")]


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(datetime(2026, 12, 4, 12, tzinfo=timezone.utc))


async def opened(tmp_path: Path, clock: FakeClock) -> Splicer:
    splicer = Splicer(tmp_path, clock, poll_s=POLL_S)
    splicer.open()
    await settle()
    return splicer


async def test_open_leaves_only_an_empty_session_dir_in_the_root(tmp_path, clock):
    (tmp_path / "stale.m4s").write_bytes(b"x")
    (tmp_path / "src-9").mkdir()
    splicer = await opened(tmp_path, clock)
    assert list(tmp_path.iterdir()) == [splicer.session_dir]
    assert list(splicer.session_dir.iterdir()) == []
    await splicer.close()


async def test_the_root_playlist_advances_on_each_poll(tmp_path, clock):
    splicer = await opened(tmp_path, clock)
    src = splicer.source_dir(0)
    write_source(src, 0, 2)
    splicer.cut_to(0, src)
    assert listed(splicer.session_dir) == ["s0-index0.m4s", "s0-index1.m4s"]
    write_source(src, 0, 3)
    await clock.advance(POLL_S)
    assert listed(splicer.session_dir)[-1] == "s0-index2.m4s"
    assert (splicer.session_dir / "s0-index2.m4s").read_bytes() == b"src-0-2"
    await splicer.close()


async def test_a_cut_adds_a_discontinuity_the_new_map_and_links_the_files(tmp_path, clock):
    splicer = await opened(tmp_path, clock)
    a, b = splicer.source_dir(0), splicer.source_dir(1)
    write_source(a, 0, 2)
    splicer.cut_to(0, a)
    write_source(b, 0, 2)
    splicer.cut_to(1, b)
    text = (splicer.session_dir / "index.m3u8").read_text()
    assert '#EXT-X-DISCONTINUITY\n#EXT-X-MAP:URI="s1-init.mp4"' in text
    assert (splicer.session_dir / "s1-init.mp4").read_bytes() == b"init-src-1"
    assert all((splicer.session_dir / name).is_file() for name in listed(splicer.session_dir))
    assert not any("/" in name for name in listed(splicer.session_dir))
    await splicer.close()


async def test_evicted_files_disappear_after_the_lag_and_a_spent_source_dir_goes(tmp_path, clock):
    splicer = await opened(tmp_path, clock)
    a, b = splicer.source_dir(0), splicer.source_dir(1)
    write_source(a, 0, 2)
    splicer.cut_to(0, a)
    write_source(b, 0, 2)
    splicer.cut_to(1, b)
    for n in range(3, 20):
        write_source(b, max(0, n - 6), min(n, 6))
        await clock.advance(POLL_S)
    assert not (splicer.session_dir / "s0-index0.m4s").exists()
    assert not (splicer.session_dir / "s0-init.mp4").exists()
    assert not a.exists()  # nothing source 0 published is kept: its pipeline dir is removed
    assert b.exists()
    await splicer.close()


async def test_close_empties_the_root_and_stops_polling(tmp_path, clock):
    splicer = await opened(tmp_path, clock)
    src = splicer.source_dir(0)
    write_source(src, 0, 2)
    splicer.cut_to(0, src)
    session = splicer.session_dir
    await splicer.close()
    assert list(tmp_path.iterdir()) == []
    write_source(src, 0, 3)
    await clock.advance(POLL_S * 4)
    assert not (session / "index.m3u8").exists()


async def test_a_missing_or_partial_source_playlist_does_not_stop_the_loop(tmp_path, clock):
    splicer = await opened(tmp_path, clock)
    src = splicer.source_dir(0)
    write_source(src, 0, 2)
    splicer.cut_to(0, src)
    (src / "index.m3u8").unlink()
    await clock.advance(POLL_S)
    (src / "index.m3u8").write_text("#EXTM3U\n#EXTINF:2.0,\n")
    await clock.advance(POLL_S)
    write_source(src, 0, 3)
    await clock.advance(POLL_S)
    assert listed(splicer.session_dir)[-1] == "s0-index2.m4s"
    await splicer.close()


async def test_a_file_error_on_one_tick_is_retried_on_the_next(tmp_path, clock):
    class FlakyFs(RealFs):
        failures = 1

        def link(self, src: Path, dst: Path) -> None:
            if self.failures:
                self.failures -= 1
                raise PermissionError("busy")
            super().link(src, dst)

    splicer = Splicer(tmp_path, clock, fs=FlakyFs(), poll_s=POLL_S)
    splicer.open()
    src = splicer.source_dir(0)
    write_source(src, 0, 2)
    with pytest.raises(OSError):
        splicer.cut_to(0, src)  # a cut that cannot link is the caller's failure to handle
    splicer.cut_to(0, src)
    write_source(src, 0, 3)
    splicer.fs.failures = 1
    await clock.advance(POLL_S)
    assert listed(splicer.session_dir)[-1] == "s0-index1.m4s"
    await clock.advance(POLL_S)
    assert listed(splicer.session_dir)[-1] == "s0-index2.m4s"
    await splicer.close()


async def test_cutting_to_a_source_without_a_playlist_raises(tmp_path, clock):
    splicer = await opened(tmp_path, clock)
    with pytest.raises(SpliceError):
        splicer.cut_to(0, splicer.source_dir(0))
    await splicer.close()


async def test_each_session_is_served_from_its_own_dir_under_an_unguessable_id(tmp_path, clock):
    splicer = await opened(tmp_path, clock)
    first = splicer.session_dir
    assert first.parent == tmp_path and re.fullmatch(r"[0-9a-f]{32}", first.name)
    assert splicer.source_dir(0) == first / "src-0"
    splicer.open()
    assert splicer.session_dir != first
    await splicer.close()


async def test_the_url_is_the_sessions_playlist_and_changes_with_each_session(tmp_path, clock):
    splicer = Splicer(tmp_path, clock, base_url=lambda: "http://192.0.2.10:8765/")
    splicer.open()
    first = splicer.url()
    assert first == f"http://192.0.2.10:8765/{splicer.session_dir.name}/index.m3u8"
    splicer.open()
    assert splicer.url() != first
    await splicer.close()


async def test_opening_the_next_session_removes_the_previous_sessions_dir(tmp_path, clock):
    splicer = await opened(tmp_path, clock)
    old = splicer.session_dir
    src = splicer.source_dir(0)
    write_source(src, 0, 2)
    splicer.cut_to(0, src)
    splicer.open()
    assert not old.exists()
    assert [p.name for p in tmp_path.iterdir()] == [splicer.session_dir.name]
    await splicer.close()


async def test_a_closed_splicer_has_no_session_dir_to_serve(tmp_path, clock):
    splicer = await opened(tmp_path, clock)
    await splicer.close()
    with pytest.raises(RuntimeError):
        splicer.session_dir


async def test_a_segment_over_the_fixed_target_raises_it_with_a_warning(tmp_path, clock, caplog):
    splicer = await opened(tmp_path, clock)
    a, b = splicer.source_dir(0), splicer.source_dir(1)
    write_source(a, 0, 2)
    splicer.cut_to(0, a)
    write_source(b, 0, 2)
    (b / "index.m3u8").write_text((b / "index.m3u8").read_text().replace("#EXTINF:2.000000,", "#EXTINF:7.400000,"))
    with caplog.at_level("WARNING", logger="director.splicer"):
        splicer.cut_to(1, b)
    assert "#EXT-X-TARGETDURATION:7" in (splicer.session_dir / "index.m3u8").read_text()
    assert any("TARGETDURATION" in r.message for r in caplog.records)
    await splicer.close()


async def test_an_unexpected_error_on_one_tick_does_not_stop_the_loop(tmp_path, clock):
    class GarbledFs(RealFs):
        garbled = 0

        def read_text(self, path: Path) -> str | None:
            if self.garbled:
                self.garbled -= 1
                raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
            return super().read_text(path)

    splicer = Splicer(tmp_path, clock, fs=GarbledFs(), poll_s=POLL_S)
    splicer.open()
    src = splicer.source_dir(0)
    write_source(src, 0, 2)
    splicer.cut_to(0, src)
    write_source(src, 0, 3)
    splicer.fs.garbled = 1
    await clock.advance(POLL_S)
    assert listed(splicer.session_dir)[-1] == "s0-index1.m4s"
    await clock.advance(POLL_S)
    assert listed(splicer.session_dir)[-1] == "s0-index2.m4s"
    await splicer.close()
