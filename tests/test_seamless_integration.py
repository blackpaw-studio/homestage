"""Seamless switching end to end below ffmpeg: the real runner and the real Splicer on tmp_path, with
source pipelines faked by writers that lay down ffmpeg-shaped playlists and segments. Every tick,
the served playlist must be valid and fully fetchable."""

import asyncio
import re
from pathlib import Path

from director.remuxer import HoldParams, empty_dir
from director.runner import Runner
from director.settings import EffectiveSettings
from director.splicer import Splicer
from tests.fakes import FakeSun
from tests.test_runner import FAKE_MAX_SLEEP_S, FRI, HARBOR, NY, RETRY, SKY, Harness, at, rule

DAY = {"type": "schedule", "days": ["fri"], "start": "10:00", "end": "23:00"}
SLOT = 60  # the shortest rotation interval keeps the run short
SEGMENT_S = 2  # coarser than the encoder's, to keep the run short


class WritingRemuxer:
    """A source pipeline that writes like ffmpeg: init, numbered segments, a 6-entry playlist."""

    def __init__(self, out_dir: Path) -> None:
        self.out_dir = out_dir
        self.running = False
        self.params = None
        self.count = 0
        self.failed: asyncio.Future = asyncio.get_running_loop().create_future()

    async def start(self, params) -> str:
        self.params = params
        empty_dir(self.out_dir)
        (self.out_dir / "init.mp4").write_bytes(b"init")
        self.running = True
        self.write(2)
        return "http://192.0.2.10:8765/index.m3u8"

    def write(self, n: int = 1) -> None:
        for _ in range(n):
            (self.out_dir / f"index{self.count}.m4s").write_bytes(b"seg")
            self.count += 1
        first = max(0, self.count - 6)
        lines = ["#EXTM3U", "#EXT-X-VERSION:7", "#EXT-X-TARGETDURATION:2", f"#EXT-X-MEDIA-SEQUENCE:{first}",
                 '#EXT-X-MAP:URI="init.mp4"']
        for i in range(first, self.count):
            lines += ["#EXTINF:2.000000,", f"index{i}.m4s"]
        (self.out_dir / "index.m3u8").write_text("\n".join(lines) + "\n")

    def fail(self, reason: str) -> None:
        self.running = False
        self.failed.set_result(reason)

    async def stop(self) -> None:
        self.running = False
        empty_dir(self.out_dir)  # as Remuxer.stop does; published hardlinks survive it
        if not self.failed.done():
            self.failed.cancel()


class CountingSplicer(Splicer):
    cuts = 0

    def cut_to(self, src_id: int, src_dir: Path) -> None:
        super().cut_to(src_id, src_dir)
        self.cuts += 1


class Rig(Harness):
    def __init__(self, tmp_path, *rules) -> None:
        value = EffectiveSettings(enabled=True, retry=RETRY, sources=(HARBOR, SKY), rules=rules, rotate_interval_s=60)
        super().__init__(tmp_path, value=value, start=at(FRI, 12))
        self.out = tmp_path / "hls"
        self.pipes: list[WritingRemuxer] = []
        self.splicer = CountingSplicer(self.out, self.clock, poll_s=SEGMENT_S / 2, base_url=lambda: "http://192.0.2.10:8765")
        self.runner = Runner(lambda: NY, self.sender, self._pipe, self.splicer, self.store, self.clock, self.settings,
                             FakeSun(NY), self.ha, max_sleep_s=FAKE_MAX_SLEEP_S, now_playing=self.now_playing)
        self.ha.on_change = self.runner.ha_changed
        self.seqs: list[int] = []

    @property
    def root(self) -> Path:
        """The served dir of the open session."""
        return self.splicer.session_dir

    def _pipe(self, out_dir: Path) -> WritingRemuxer:
        pipe = WritingRemuxer(out_dir)
        self.pipes.append(pipe)
        return pipe

    async def run_for(self, seconds: int) -> None:
        for _ in range(seconds // SEGMENT_S):
            for pipe in self.pipes:
                if pipe.running:
                    pipe.write()
            await self.clock.advance(SEGMENT_S)
            self.check()

    def check(self) -> None:
        text = (self.root / "index.m3u8").read_text()
        lines = text.splitlines()
        assert lines[0] == "#EXTM3U" and "#EXT-X-ENDLIST" not in text
        seq = int(re.search(r"#EXT-X-MEDIA-SEQUENCE:(\d+)", text).group(1))
        assert not self.seqs or seq >= self.seqs[-1], "MEDIA-SEQUENCE never goes back"
        self.seqs.append(seq)
        disc_seq = int(re.search(r"#EXT-X-DISCONTINUITY-SEQUENCE:(\d+)", text).group(1))
        assert disc_seq + lines.count("#EXT-X-DISCONTINUITY") == self.splicer.cuts - 1, "one per cut after the first"
        for i, line in enumerate(lines):
            if line == "#EXT-X-DISCONTINUITY":
                assert lines[i + 1].startswith("#EXT-X-MAP:")
        names = [ln for ln in lines if ln and not ln.startswith("#")]
        names += re.findall(r'#EXT-X-MAP:URI="([^"]+)"', text)
        assert names and all("/" not in n and not n.startswith("src-") for n in names)
        assert all((self.root / n).is_file() for n in names), "every listed file can be fetched"


async def test_three_switches_and_a_hold_keep_one_valid_playlist(tmp_path):
    rig = Rig(tmp_path, rule("a", DAY, source_id="camera", mode="rotate"), rule("b", DAY, source_id="sky", mode="rotate"))
    async with rig:
        rig.check()
        for _ in range(3):
            await rig.run_for(SLOT)
        assert rig.splicer.cuts == 4
        rig.pipes[-1].fail("ffmpeg exited 1")  # path 4: the hold card goes in, then the retry
        await rig.run_for(20)
        assert any(isinstance(p.params, HoldParams) for p in rig.pipes)
        assert rig.splicer.cuts == 6
        assert rig.sender.calls == 1 and rig.sender.sessions[0].stops == 0
        assert rig.state == "playing"
        assert len([p for p in rig.pipes if p.running]) == 1
        spent = [p.out_dir for p in rig.pipes[:-3]]
        assert spent and not any(d.exists() for d in spent), "spent source dirs are removed"
