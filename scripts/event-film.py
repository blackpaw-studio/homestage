"""Film the event card: scripted scenes played through the real feed at the encoder's own settings, faster than life.

    uv run --frozen python scripts/event-film.py --out <dir> [--scene party ...] [--name Rowan] [--age 7]
    uv run --frozen python scripts/event-film.py --out <dir> --digits     the numbers, on one sheet

Each scene writes <scene>.mp4 and <scene>.png, a contact sheet of the part that matters:

    party       the entrance, the number gathering and letting go, a song change, and the next number
    pause       a paused song fading out after its minute
    no-music    no player
    no-age      no number: only the ambient motion
    fine-print  messages taking turns, and a song change above them
    alert       a weather alert arriving in the header

`--messages <file>` puts the file's lines, one message each, on the card in every scene; without it only fine-print has
some, made up. `--stills 10.2,14` adds full-size frames at those moments of each scene. The clock is a fake one, so a
film is the same every time. Needs ffmpeg on the PATH. Not a test: nothing here asserts anything.
"""

from __future__ import annotations

import argparse
import asyncio
import math
import subprocess
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw  # noqa: E402

from director.activities.alert_rotation import AlertRotation  # noqa: E402
from director.activities.board import ActivityBoard  # noqa: E402
from director.card import CARD_SIZE_DEFAULT, ENCODE_FPS  # noqa: E402
from director.card.event.bench import SONGS, artwork_of  # noqa: E402
from director.card.event.feed import EventFeed  # noqa: E402
from director.card.event.model import EventKit, EventSessions, EventSpec  # noqa: E402
from director.card.event.scene import Scene  # noqa: E402
from director.card.event.still import STILL_S  # noqa: E402
from director.card.render_pool import inline_pool  # noqa: E402
from director.card.service import with_header  # noqa: E402
from director.now_playing_state import NpState  # noqa: E402
from director.remuxer import card_argv  # noqa: E402
from tests import header_trace  # noqa: E402
from tests.fakes import FakeClock  # noqa: E402
from tests.test_card_feed import FakeHa  # noqa: E402
from tests.test_header_alert import activity as alert_activity  # noqa: E402

START = datetime(2026, 12, 12, 23, 0, tzinfo=timezone.utc)
SHEET_W = 2000
MESSAGES = ("Cake is served at three.", "The cat has asked not to be sung to.",
            "Tonight’s forecast: confetti, clearing by Tuesday.", "Balloon 17 of 24 is “just resting”.")
DIGIT_AGES = (*range(1, 10), 10, 47, 88, 100, 108, 120)
DIGIT_BAND = (90, 100, 998, 450)


@dataclass(frozen=True)
class Film:
    seconds: float
    sheet: tuple[float, float, float]  # from, to, step
    songs: tuple[tuple[float, int, str], ...] = ()  # (when, which song, what the player says)
    start: float = 0.0  # the show is already this old
    aged: bool = True
    alert_at: float | None = None
    columns: int = 5


FILMS = {
    "party": Film(76.0, (0.0, 37.0, 1.0), ((0.0, 0, "playing"), (32.0, 1, "playing")), columns=6),
    "pause": Film(10.0, (3.0, 5.6, .2), ((0.0, 0, "playing"), (40.0, 0, "paused")), start=96.0),
    "no-music": Film(12.0, (0.0, 11.0, 1.0)),
    "no-age": Film(24.0, (0.0, 23.0, 2.0), ((0.0, 2, "playing"),), aged=False),
    "fine-print": Film(45.0, (4.0, 44.0, 2.0), ((0.0, 0, "playing"), (22.0, 1, "playing"))),
    "alert": Film(8.0, (1.6, 3.4, .2), ((0.0, 0, "playing"),), start=8.0, alert_at=10.0),
}


class Player:
    """What a scene's player says at each moment."""

    def __init__(self, film: Film, clock: FakeClock) -> None:
        self._songs, self._clock = film.songs, clock

    def _now(self) -> tuple[float, int, str] | None:
        return next((s for s in reversed(self._songs) if s[0] <= self._clock.monotonic()), None)

    def state(self, device_id: str) -> NpState | None:
        now = self._now()
        if now is None:
            return None
        title, artist = SONGS[now[1]]
        return NpState(status="connected", play_state=now[2], title=title, artist=artist, artwork_hash=str(now[1]))

    def artwork(self, device_id: str) -> Image.Image | None:
        now = self._now()
        return None if now is None else artwork_of(now[1])

    def name(self, device_id: str) -> str:
        return device_id

    def add_listener(self, listener: object) -> object:
        return lambda: None


def encoder(out: Path) -> subprocess.Popen:
    """The card encoder exactly as the remuxer runs it, into one mp4 instead of HLS."""
    argv = card_argv(CARD_SIZE_DEFAULT, ENCODE_FPS, threads=2)
    argv = argv[:argv.index("hls") - 1]
    return subprocess.Popen([*argv, "-movflags", "+faststart", "-y", str(out)], stdin=subprocess.PIPE)


def contact_sheet(frames: list[tuple[float, Image.Image]], columns: int) -> Image.Image:
    w = SHEET_W // columns
    h = round(w * frames[0][1].height / frames[0][1].width)
    sheet = Image.new("RGB", (w * columns, h * math.ceil(len(frames) / columns)))
    draw = ImageDraw.Draw(sheet)
    for i, (t, frame) in enumerate(frames):
        at = i % columns * w, i // columns * h
        sheet.paste(frame.resize((w, h), Image.Resampling.LANCZOS), at)
        draw.text((at[0] + 6, at[1] + h - 16), f"{t:.2f}", fill="white")
    return sheet


async def shoot(name: str, film: Film, spec: EventSpec, out: Path, stills: tuple[float, ...]) -> None:
    clock, ha, size = FakeClock(START), FakeHa(), CARD_SIZE_DEFAULT.w
    ha.data = {**ha.data, "nws.alerts": header_trace._no_alerts(START)}
    board = ActivityBoard(lambda: (alert_activity(),), ha)
    alerts = AlertRotation(clock.monotonic, lambda: header_trace.ROTATE_S)
    kit = EventKit(Player(film, clock),
                   lambda inner: with_header(inner, header_trace.TZ, board, clock, alerts=alerts).with_clock(False),
                   EventSessions(), inline_pool, size)
    spec = replace(spec, age=spec.age if film.aged else None, player="stage" if film.songs else None)
    feed = EventFeed(name, spec, kit, clock, inline_pool())
    await feed.start()
    while clock.monotonic() < film.start:  # a song shown on the way there needs a few looks
        await clock.advance(min(2.0, film.start - clock.monotonic()))
        feed.frame_bytes()
    first, last, step = film.sheet
    wanted = {round((first + i * step) * ENCODE_FPS) for i in range(round((last - first) / step) + 1)}
    full = {round(s * ENCODE_FPS) for s in stills}
    kept: list[tuple[float, Image.Image]] = []
    film_to = encoder(out / f"{name}.mp4")
    try:
        for i in range(round(film.seconds * ENCODE_FPS)):
            await clock.advance(1 / ENCODE_FPS)
            if film.alert_at is not None and clock.monotonic() >= film.alert_at and "nws.alerts" in ha.data:
                header_trace._issue(*header_trace._three(START))(ha)
                film = replace(film, alert_at=None)
            frame = feed.frame_bytes()
            film_to.stdin.write(frame)
            if i in wanted or i in full:
                image = Image.frombytes("RGB", (size, size), frame)
                if i in wanted:
                    kept.append((i / ENCODE_FPS, image))
                if i in full:
                    image.save(out / f"{name}-{i / ENCODE_FPS:.2f}.png")
    finally:
        film_to.stdin.close()
        film_to.wait()
        await feed.stop()
    contact_sheet(kept, film.columns).save(out / f"{name}.png")
    print(f"{name}: {round(film.seconds * ENCODE_FPS)} frames -> {out}")


def digits(spec: EventSpec, out: Path) -> None:
    rows = [(age, Scene(replace(spec, age=age)).frame(STILL_S).crop(DIGIT_BAND)) for age in DIGIT_AGES]
    contact_sheet(rows, 4).save(out / "digits.png")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--scene", nargs="*", choices=FILMS, default=list(FILMS))
    parser.add_argument("--name", default="Rowan")
    parser.add_argument("--age", type=int, default=7)
    parser.add_argument("--messages", type=Path, help="a text file, one message per line")
    parser.add_argument("--stills", default="", help="comma-separated seconds into each scene")
    parser.add_argument("--digits", action="store_true", help="only the sheet of numbers")
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    lines = args.messages.read_text(encoding="utf-8").splitlines() if args.messages else ()
    spec = EventSpec(args.name, args.age, messages=tuple(line for line in lines if line.strip()))
    if args.digits:
        digits(spec, args.out)
        return 0
    stills = tuple(float(s) for s in args.stills.split(",") if s)
    for name in args.scene:
        shown = replace(spec, messages=spec.messages or MESSAGES) if name == "fine-print" else spec
        asyncio.run(shoot(name, FILMS[name], shown, args.out, stills))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
