"""Film the header's motion: the scripted `reel` played through a real card feed at the real 1088 frame, 30 fps.

    uv run --frozen python scripts/header-film.py --out <dir> [--paint-cost 0.015] [--scenario reel]

The feed runs on a fake clock, so the film is the same every time and takes no real time to play. Every frame the
sampler takes (what the encoder would be given) is a frame of the video. Written to <dir>:

    reel.mp4         the whole card, 30 fps
    reel-slow.mp4    the same at a quarter of the speed, every frame held four times: the frame cadence, visible
    reel-band.mp4    only the header band, at twice the size
    beat-<n>-<name>.png   one filmstrip per beat: the band every FILMSTRIP_STEP frames from the move's start

Needs ffmpeg on the PATH. Not a test: nothing here asserts anything.
"""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from director.card import ENCODE_FPS  # noqa: E402
from director.card.header.tokens import FRAME, RESERVE  # noqa: E402
from tests import header_trace  # noqa: E402

BACKDROP = (92, 100, 118)  # light enough that the black capsules read, dark enough for the clock's white
FILMSTRIP_STEP = 4  # frames between the strip's rows (133 ms at 30 fps)
FILMSTRIP_ROWS = 10  # 1.2 s from the move's start: past the spring's settling
SLOW_FACTOR = 4
BEATS = ("appear", "swap", "width-change", "compact-appear", "compact-close", "compact-reopen", "disappear")
CRF = "12"


def encoder(out: Path, size: tuple[int, int], vf: str | None = None) -> subprocess.Popen:
    """ffmpeg reading raw rgb24 frames of `size` on stdin, at the encoder's rate, into an H.264 mp4."""
    filters = ["-vf", vf] if vf else []
    argv = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pixel_format", "rgb24",
            "-video_size", f"{size[0]}x{size[1]}", "-framerate", str(ENCODE_FPS), "-i", "pipe:0", *filters,
            "-c:v", "libx264", "-preset", "slow", "-crf", CRF, "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
    return subprocess.Popen(argv, stdin=subprocess.PIPE)


def slow(src: Path, out: Path) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vf", f"setpts={SLOW_FACTOR}*PTS",
                    "-r", str(ENCODE_FPS), "-c:v", "libx264", "-preset", "slow", "-crf", CRF, "-pix_fmt", "yuv420p",
                    "-an", str(out)], check=True)


def filmstrip(rows: list[Image.Image]) -> Image.Image:
    strip = Image.new("RGB", (FRAME, RESERVE * len(rows)))
    for i, row in enumerate(rows):
        strip.paste(row, (0, i * RESERVE))
    return strip


async def film(scenario, out: Path, paint_cost: float) -> None:
    out.mkdir(parents=True, exist_ok=True)
    moves = scenario.moves
    wanted = {round((m * ENCODE_FPS) + k * FILMSTRIP_STEP) for m in moves for k in range(FILMSTRIP_ROWS)}
    bands: dict[int, Image.Image] = {}
    full = encoder(out / "reel.mp4", (FRAME, FRAME))
    band = encoder(out / "reel-band.mp4", (FRAME, RESERVE), vf=f"scale={FRAME * 2}:{RESERVE * 2}:flags=lanczos")

    def on_sample(t: float, frame: bytes) -> None:
        full.stdin.write(frame)
        top = frame[: FRAME * RESERVE * 3]  # the band is the top rows of an RGB frame
        band.stdin.write(top)
        index = round(t * ENCODE_FPS)
        if index in wanted:
            bands[index] = Image.frombytes("RGB", (FRAME, RESERVE), top)

    try:
        trace = await header_trace.play(scenario, "card", (paint_cost,) if paint_cost else (), frame_px=FRAME,
                                        backdrop=BACKDROP, on_sample=on_sample)
    finally:
        for proc in (full, band):
            proc.stdin.close()
            proc.wait()
    slow(out / "reel.mp4", out / "reel-slow.mp4")
    for n, move in enumerate(moves):
        name = BEATS[n] if len(BEATS) == len(moves) else f"move{n}"
        first = round(move * ENCODE_FPS)
        rows = [bands[i] for k in range(FILMSTRIP_ROWS) if (i := first + k * FILMSTRIP_STEP) in bands]
        filmstrip(rows).save(out / f"beat-{n + 1}-{name}.png")
    print(f"{len(trace.ticks)} frames, {len(moves)} beats -> {out}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--paint-cost", type=float, default=0.015, help="seconds a header paint takes (0: instant)")
    parser.add_argument("--scenario", default="reel", help="a scenario function of tests/header_trace.py")
    args = parser.parse_args(argv)
    asyncio.run(film(getattr(header_trace, args.scenario)(), args.out, args.paint_cost))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
