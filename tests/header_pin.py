"""The one-activity header, pinned: every frame a single island paints, as crc32 digests.

Two kinds of pin, both computed here and compared with `tests/fixtures/header/single-pin.json`:

* the sequence of frames painted through the scripted trace scenarios that only ever show one island (card feed,
  with instant and costly paint);
* `paint_header` over a fixed backdrop for each template, at 9:14 and 10:30, with the clock on and off.

The digests depend on the bundled fonts and the Pillow pinned in uv.lock, like the card baselines.
Regenerate (only with sign-off): `uv run --frozen python scripts/header-pin.py --write`.
"""

from __future__ import annotations

import json
import zlib
from datetime import datetime, timedelta
from pathlib import Path
from types import MappingProxyType

from PIL import Image

from director.activities.model import Activity
from director.activities.now_playing_entities import Art, _square
from director.card.header.paint import paint_header
from director.card.header.tokens import FRAME, RESERVE
from director.ha import EntityData
from tests.header_trace import animating_card, off_on_off, play, retarget, rollover, width_change
from tests.test_header_alert import activity as alert_activity
from tests.test_header_alert import wire
from tests.test_header_island import TIMES, Ha, cover, garage, header
from tests.test_header_rain import entity as rain_entity
from tests.test_header_rain import rain_activity, storm
from tests.test_header_score import game, score_activity
from tests.test_rain_coarse import activity as coarse_activity
from tests.test_rain_coarse import coarse_entity

PIN_PATH = Path(__file__).parent / "fixtures" / "header" / "single-pin.json"
BOTTOM_PIN_PATH = Path(__file__).parent / "fixtures" / "header" / "bottom-pin.json"
NP_PIN_PATH = Path(__file__).parent / "fixtures" / "header" / "np-island-pin.json"
CALENDAR_PIN_PATH = Path(__file__).parent / "fixtures" / "header" / "calendar-pin.json"
TRACE_SCENARIOS = (off_on_off, rollover, retarget, animating_card, width_change)
PAINT_COSTS = {"instant": (), "costly": (0.04,)}
STATIC_TIMES = ("9:14", "10:30")
BACKDROP = (52, 58, 70)


def _alert_ha(now: datetime) -> Ha:
    alert = wire(onset=now - timedelta(hours=1), ends=now + timedelta(hours=7))
    return Ha(nws__alerts=EntityData("1", MappingProxyType({"alerts": [alert]})))


TEMPLATES = {
    "text": lambda now: (garage(), Ha(cover__garage=cover())),
    "alert": lambda now: (alert_activity(), _alert_ha(now)),
    "rain": lambda now: (rain_activity(), Ha(sensor__rain=rain_entity(now, storm()))),
    "score": lambda now: (score_activity(), Ha(sensor__game=game())),
    "score-final": lambda now: (score_activity(),
                                Ha(sensor__game=game("POST", quarter=4, clock="Final", show_final=True))),
    # The built-in 15-minute feed: rain on the way, raining with a stop, raining all hour.
    "rain-coarse-soon": lambda now: (coarse_activity(), Ha(weather__rain=coarse_entity(now, [0, 0, 1.2, 0.5, 0, 0]))),
    "rain-coarse-now": lambda now: (coarse_activity(), Ha(weather__rain=coarse_entity(now, [1.2, 2.5, 0, 0, 0, 0]))),
    "rain-coarse-all": lambda now: (coarse_activity(), Ha(weather__rain=coarse_entity(now, [0.8] * 6))),
}
COARSE_PAIR_KEY = "rain-coarse-pair-9:14-noclock"


def static_digest(template: str, at: str, clock: bool) -> int:
    now = TIMES[at]
    activity, ha = TEMPLATES[template](now)
    pose = header(activity, ha=ha, clock=clock).pose(now, None)
    assert pose.island is not None, f"{template} drew no island"
    return zlib.crc32(paint_header(Image.new("RGB", (FRAME, RESERVE), BACKDROP), pose).tobytes())


def bottom_frame(template: str = "text", at: str = "9:14") -> Image.Image:
    """`template`'s header painted at the bottom of a bare video square: the frame the bottom pin digests."""
    now = TIMES[at]
    activity, ha = TEMPLATES[template](now)
    pose = header(activity, ha=ha, clock=True).pose(now, None)
    assert pose.island is not None, f"{template} drew no island"
    return paint_header(Image.new("RGB", (FRAME, FRAME), BACKDROP), pose, "bottom")


def bottom_pins() -> dict[str, int]:
    """Digests of the bottom-position header, one per static time. Not part of single-pin.json."""
    return {f"text-{at}-clock-bottom": zlib.crc32(bottom_frame("text", at).tobytes()) for at in STATIC_TIMES}


NP_ENTITY = "now_playing.atv_den"
NP_LENGTH_S, NP_POSITION_S = 337.0, 120.0  # "Blue in Green", a little over a third in
NP_STATES = ("playing", "paused")
NP_ART_RED, NP_ART_GREEN, NP_ART_BLUE = 200, 60, 120


def np_artwork() -> Art:
    """Synthetic artwork, thumbnailed the way real artwork is (rounded corners): red falls with y, green rises with x,
    blue is flat. Deterministic, no files."""
    tile = Image.new("RGBA", (128, 128))
    tile.putdata([(NP_ART_RED - y, NP_ART_GREEN + x, NP_ART_BLUE, 255) for y in range(128) for x in range(128)])
    return Art("gradient", _square(tile))


NP_TINT = (40, 160, 220)  # the tinted pin's accent (what the artwork's extraction would give, fixed here)
NP_TINTED = "tinted"


def np_frame(state: str = "playing", clock: bool = True, at: str = "9:14",
             tint: tuple[int, int, int] | None = None) -> Image.Image:
    """The Now Playing island (music, synthetic artwork, a bar part-way along) over the header band at `at`."""
    now = TIMES[at]
    attributes = {"title": "Blue in Green", "artist": "Miles Davis", "position": NP_POSITION_S,
                  "duration": NP_LENGTH_S, "updated_at": now, "artwork": np_artwork(), "icon": None, "tint": tint}
    activity = Activity(id="np", name="Now playing", enabled=True, entity=NP_ENTITY, template={"type": "now_playing"})
    ha = Ha(**{NP_ENTITY.replace(".", "__"): EntityData(state, MappingProxyType(attributes))})
    pose = header(activity, ha=ha, clock=clock).pose(now, None)
    assert pose.island is not None, "now playing drew no island"
    return paint_header(Image.new("RGB", (FRAME, RESERVE), BACKDROP), pose)


def np_pins() -> dict[str, int]:
    """Digests of the Now Playing island, playing and paused. Not part of single-pin.json."""
    pins = {f"now_playing-{state}-9:14-clock": zlib.crc32(np_frame(state).tobytes()) for state in NP_STATES}
    pins[f"now_playing-{NP_TINTED}-9:14-clock"] = zlib.crc32(np_frame(tint=NP_TINT).tobytes())
    return pins


CALENDAR_STATES = {"countdown": 25, "soon": 2, "now": 0}  # minutes to the event's start; 0: it has begun
CALENDAR_KINDS = ("lone", "compact")


def calendar_frame(state: str, kind: str = "lone", clock: bool = True, at: str = "9:14") -> Image.Image:
    """The next-up chip, alone or as the compact beside the garage island, over the header band at `at`: the event
    (a dentist visit, 45 min) starts `CALENDAR_STATES[state]` minutes after `at`, or a minute before it for "now"."""
    from tests.test_header_calendar import activity as calendar_activity
    from tests.test_header_calendar import agenda, timed

    now = TIMES[at]
    minutes = CALENDAR_STATES[state]
    visit = timed("Dentist", now + timedelta(minutes=minutes) if minutes else now - timedelta(minutes=1))
    ha = Ha(agenda__today=agenda(visit), cover__garage=cover())
    activities = (calendar_activity(),) if kind == "lone" else (garage(), calendar_activity())
    pose = header(*activities, ha=ha, clock=clock).pose(now, None)
    assert pose.island is not None, "the calendar chip drew no island"
    assert (pose.compact is not None) == (kind == "compact"), f"unexpected pair shape for {kind}"
    return paint_header(Image.new("RGB", (FRAME, RESERVE), BACKDROP), pose)


def calendar_key(state: str, kind: str, clock: bool = True) -> str:
    return f"calendar-{kind}-{state}-9:14-{'clock' if clock else 'noclock'}"


def calendar_pins() -> dict[str, int]:
    """Digests of the calendar chip: the lone island and the compact, at each countdown state, with the clock on; the
    lone island also with it off. Not part of single-pin.json."""
    pins = {calendar_key(state, kind): zlib.crc32(calendar_frame(state, kind).tobytes())
            for kind in CALENDAR_KINDS for state in CALENDAR_STATES}
    pins[calendar_key("countdown", "lone", clock=False)] = zlib.crc32(
        calendar_frame("countdown", "lone", clock=False).tobytes())
    return pins


def coarse_pair_digest() -> int:
    """The coarse rain as the primary island with a compact beside it."""
    now = TIMES["9:14"]
    ha = Ha(weather__rain=coarse_entity(now, [0, 0, 1.2, 0.5, 0, 0]), cover__garage=cover())
    pose = header(coarse_activity(), garage(), ha=ha, clock=False).pose(now, None)
    assert pose.island is not None, "the coarse pair drew no island"
    return zlib.crc32(paint_header(Image.new("RGB", (FRAME, RESERVE), BACKDROP), pose).tobytes())


def static_pins() -> dict[str, int]:
    pins = {f"{t}-{at}-{'clock' if clock else 'noclock'}": static_digest(t, at, clock)
            for t in TEMPLATES for at in STATIC_TIMES for clock in (True, False)}
    return {**pins, COARSE_PAIR_KEY: coarse_pair_digest()}


async def trace_pin(scenario, cost: str) -> list[int]:
    trace = await play(scenario(), "card", PAINT_COSTS[cost])
    return [tk.digest for tk in trace.painted]


async def trace_pins() -> dict[str, list[int]]:
    return {f"{s.__name__}-{cost}": await trace_pin(s, cost) for s in TRACE_SCENARIOS for cost in PAINT_COSTS}


def load_calendar() -> dict:
    return json.loads(CALENDAR_PIN_PATH.read_text())


def load_np() -> dict:
    return json.loads(NP_PIN_PATH.read_text())


def load() -> dict:
    return json.loads(PIN_PATH.read_text())
