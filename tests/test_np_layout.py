"""The Now Playing card layout (v2): parity with the design's type-spec, and the invariants."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from director.card.layout import Dot, Rect, Text
from director.card.np_layout import (
    FRAME,
    MARGIN,
    Art,
    ArtInfo,
    NpIdle,
    NpMedia,
    Scrim,
    Wash,
    content_for,
    idle_line,
    layout_now_playing,
)
from director.card.np_render import metrics
from director.now_playing_state import NpState

SPEC = Path(__file__).parent / "fixtures/np/type-spec.json"
MEASURE, CAP = metrics(2.0)  # the design's paint scale: 2x at 1088
ANCHOR = {"left": "ls", "center": "ms", "right": "rs"}
ART = {"tv": ArtInfo(1920, 1080, "#192a2f"), "music": ArtInfo(1200, 1200, "#341b14"),
       "long": ArtInfo(1920, 1080, "#262b1c")}
TV = NpMedia(now="9:14", app="Apple TV+", title="Woe’s Hollow", series="Severance", season=2, episode=4,
             position=23 * 60 + 14, duration=41 * 60 + 2, art=ART["tv"])
# The design's five states, as card content.
STATES = {
    "tv": TV,
    "music": NpMedia(now="9:14", app="Music", title="Glass Horizon", artist="The Quiet Hours", album="Low Tide",
                     position=102, duration=231, art=ART["music"]),
    "paused": NpMedia(**{**TV.__dict__, "paused": True}),
    "noart": NpMedia(now="9:14", app="Channels", title="The Keeper’s Log", series="Harbor Lights", season=1,
                     episode=3, position=14 * 60 + 2, duration=38 * 60 + 47),
    "long": NpMedia(now="9:14", app="Netflix", series="Harbor Lights: The Complete Coastal Chronicles", season=3,
                    episode=11,
                    title="The Night Everyone at the Lighthouse Finally Remembered Why They Came Back",
                    position=5 * 60 + 40, duration=52 * 60 + 10, art=ART["long"]),
}


def ops(content: NpMedia | NpIdle) -> list:
    out = layout_now_playing(content, MEASURE, CAP)
    return [*out.static, *out.moving]


def texts(content: NpMedia | NpIdle) -> list[Text]:
    return [op for op in ops(content) if isinstance(op, Text)]


def rgba(op: Rect) -> str:
    if op.alpha == 1:
        return op.fill
    r, g, b = (int(op.fill[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},{op.alpha})"


def as_spec(op) -> dict:
    """An op in type-spec.json's shape, minus what the spec adds for people (role, width, src)."""
    if isinstance(op, Text):
        return {"op": "text", "text": op.s, "px": op.size, "weight": op.weight, "color": op.color, "x": op.x,
                "baseline": op.base, "anchor": ANCHOR[op.align]}
    if isinstance(op, Rect):
        return {"op": "rect", "x": op.x, "y": op.y, "w": op.w, "h": op.h, "r": op.r, "fill": rgba(op)}
    if isinstance(op, Wash):
        return {"op": "wash", "tint": op.tint, "mix": op.mix}
    if isinstance(op, Scrim):
        return {"op": "scrim", "y0": op.y0, "y1": op.y1, "a0": op.a0, "a1": op.a1, "color": op.color}
    if isinstance(op, Art):
        shadow = None if op.shadow is None else {"dy": op.shadow.dy, "blur": op.shadow.blur,
                                                  "alpha": op.shadow.alpha}
        return {"op": "art", "x": op.x, "y": op.y, "w": op.w, "h": op.h, "r": op.r,
                "fade": list(op.fade) if op.fade else None, "shadow": shadow}
    raise AssertionError(f"unexpected op {op!r}")


def canonical(entries: list[dict]) -> list[str]:
    drop = {"role", "width", "src"}
    return sorted(json.dumps({k: v for k, v in e.items() if k not in drop}, sort_keys=True) for e in entries)


@pytest.mark.parametrize("state", list(STATES))
def test_layout_matches_the_v2_type_spec_exactly(state: str) -> None:
    spec = [e for e in json.loads(SPEC.read_text())["states"][state] if e["op"] != "fill"]
    v3_clock = {"px": 84, "baseline": 121}  # the shared clock grew in v3; the rest of v2 holds until step 8
    spec = [{**e, **v3_clock} if e.get("text") == "9:14" and e.get("baseline") == 107 else e for e in spec]
    assert canonical([as_spec(op) for op in ops(STATES[state])]) == canonical(spec)


def extent(op: Text) -> tuple[float, float]:
    w = MEASURE(op.s, op.size, op.weight)
    x0 = {"left": op.x, "center": op.x - w / 2, "right": op.x - w}[op.align]
    return x0, x0 + w


LONG_APP = "The Extraordinarily Long Streaming Service Name That Nobody Would Ever Ship+"
EDGE_CASES = {
    **STATES,
    "long-noart": NpMedia(**{**STATES["long"].__dict__, "art": None}),
    "long-app": NpMedia(**{**TV.__dict__, "app": LONG_APP}),
    "long-app-noart": NpMedia(**{**STATES["noart"].__dict__, "app": LONG_APP}),
    "long-word": NpMedia(**{**TV.__dict__, "title": "Pneumonoultramicroscopicsilicovolcanoconiosis-Extravaganza"}),
    "poster": NpMedia(**{**TV.__dict__, "art": ArtInfo(800, 1200, "#2c1b26")}),
    "hour": NpMedia(**{**TV.__dict__, "position": 3 * 3600 + 59 * 60, "duration": 4 * 3600}),
    "live": NpMedia(**{**TV.__dict__, "duration": None}),
    "live-paused": NpMedia(**{**TV.__dict__, "duration": None, "paused": True}),
    "idle": NpIdle(now="12:59", line="Nothing playing on " + "Living Room " * 12 + "Apple TV"),
}


@pytest.mark.parametrize("case", list(EDGE_CASES))
def test_every_run_stays_inside_the_margins_and_every_box_inside_the_frame(case: str) -> None:
    for op in ops(EDGE_CASES[case]):
        if isinstance(op, Text):
            x0, x1 = extent(op)
            assert MARGIN - 1 <= x0 and x1 <= FRAME - MARGIN + 1, op  # 1 px: advance widths are fractional
            assert op.size <= op.base <= FRAME, op
        elif isinstance(op, (Rect, Art)):
            assert 0 <= op.x and op.x + op.w <= FRAME and 0 <= op.y and op.y + op.h <= FRAME, op


@pytest.mark.parametrize("case", [k for k, v in EDGE_CASES.items() if isinstance(v, NpMedia)])
def test_the_clock_is_drawn_whole_centred_at_the_top(case: str) -> None:
    clocks = [op for op in texts(EDGE_CASES[case]) if op.base == 121]
    assert [(op.s, op.x, op.align, op.size, op.weight) for op in clocks] == [("9:14", FRAME / 2, "center", 84, 600)]


def test_a_long_series_is_cut_but_keeps_its_season_and_episode() -> None:
    subtitle = next(op for op in texts(STATES["long"]) if op.base == 900)
    assert subtitle.s.endswith("… · S3, E11")
    assert subtitle.s.startswith("Harbor Lights")


def test_items_of_an_hour_or_longer_show_hours_in_both_times() -> None:
    times = {op.s for op in texts(EDGE_CASES["hour"]) if op.base == 1032}
    assert times == {"3:59:00", "−0:01:00"}


def test_items_under_an_hour_show_minutes_and_seconds() -> None:
    times = {op.s for op in texts(TV) if op.base == 1032}
    assert times == {"23:14", "−17:48"}


def test_live_shows_a_gold_dot_and_live_with_no_bar_or_times() -> None:
    moving = layout_now_playing(EDGE_CASES["live"], MEASURE, CAP).moving
    assert not [op for op in moving if isinstance(op, Rect)]
    dot = next(op for op in moving if isinstance(op, Dot))
    live = next(op for op in moving if isinstance(op, Text))
    assert (live.s, live.color, live.size, live.weight, live.base) == ("Live", "#ffb547", 48, 600, 1032)
    assert dot.fill == "#ffb547" and dot.x == MARGIN and dot.x + dot.d < live.x
    cap = CAP(48, 600)
    assert dot.y + dot.d / 2 == pytest.approx(1032 - cap / 2, abs=0.5)  # centred on the cap height
    assert len(moving) == 2


def test_live_paused_shows_the_pause_glyph_and_paused_with_no_time() -> None:
    moving = layout_now_playing(EDGE_CASES["live-paused"], MEASURE, CAP).moving
    assert [op.s for op in moving if isinstance(op, Text)] == ["Paused"]
    assert len([op for op in moving if isinstance(op, Rect)]) == 2  # the two pause bars, no track


def test_the_text_block_keeps_its_place_without_a_bar() -> None:
    assert layout_now_playing(EDGE_CASES["live"], MEASURE, CAP).static == layout_now_playing(TV, MEASURE, CAP).static


def test_an_episode_without_its_own_title_takes_the_series_as_title() -> None:
    for art in (ART["tv"], None):
        for title in (None, "Severance"):
            content = NpMedia(**{**TV.__dict__, "title": title, "art": art})
            runs = {op.s for op in texts(content)}
            assert "Severance" in runs and "S2, E4" in runs, (art, title)
            assert "Severance · S2, E4" not in runs


def test_the_bar_fills_to_the_position_and_turns_grey_when_paused() -> None:
    def fill(content: NpMedia) -> Rect:
        return [op for op in layout_now_playing(content, MEASURE, CAP).moving if isinstance(op, Rect)][1]

    assert (fill(TV).w, fill(TV).fill, fill(TV).alpha) == (round(960 * TV.position / TV.duration), "#ffb547", 1)
    assert (fill(STATES["paused"]).fill, fill(STATES["paused"]).alpha) == ("#ffffff", 0.42)
    start = NpMedia(**{**TV.__dict__, "position": 1})
    assert fill(start).w == 12  # at least a round cap once it has started
    at_zero = layout_now_playing(NpMedia(**{**TV.__dict__, "position": 0}), MEASURE, CAP).moving
    assert len([op for op in at_zero if isinstance(op, Rect)]) == 1  # the track alone


def test_idle_is_a_clock_face_with_one_quiet_line() -> None:
    out = layout_now_playing(NpIdle(now="9:14", line="Nothing playing on Den"), MEASURE, CAP)
    assert out.moving == ()
    clock, line = [op for op in out.static if isinstance(op, Text)]
    assert (clock.s, clock.align, clock.x, clock.weight, clock.size) == ("9:14", "center", FRAME / 2, 700, 322)
    assert (line.s, line.align, line.x, line.color) == ("Nothing playing on Den", "center", FRAME / 2, "#9e9ea6")
    assert clock.base < line.base
    top, bottom = clock.base - CAP(clock.size, 700), line.base
    assert abs((top + bottom) / 2 - FRAME / 2) < 40  # the pair sits mid-frame


def test_a_long_idle_line_shrinks_then_ellipsizes() -> None:
    line = next(op for op in texts(EDGE_CASES["idle"]) if op.color == "#9e9ea6")
    assert line.size == 44 and line.s.endswith("…")


NOW = datetime(2026, 12, 8, 21, 14, tzinfo=UTC)


@pytest.mark.parametrize(("state", "line"), [
    (NpState(status="connected", play_state="idle"), "Nothing playing on Den"),
    (NpState(status="connected", play_state="stopped"), "Nothing playing on Den"),
    (NpState(status="connecting"), "Waiting for Den"),
    (NpState(status="needs_repair"), "Den needs re-pair"),
])
def test_idle_wording_follows_the_link_and_play_state(state: NpState, line: str) -> None:
    assert idle_line(state, "Den") == line
    assert content_for(state, NOW, "9:14", "Den", None) == NpIdle(now="9:14", line=line)


def playing(**kw) -> NpState:
    base = dict(status="connected", play_state="playing", app_id="com.apple.TVWatchList", app_name="TV",
                title="Woe’s Hollow", position=100.0, duration=600.0, updated_at=NOW)
    return NpState(**{**base, **kw})


def test_the_position_advances_on_the_clock_while_playing_and_stops_at_the_end() -> None:
    assert content_for(playing(), NOW + timedelta(seconds=7), "9:14", "Den", None).position == 107
    assert content_for(playing(), NOW + timedelta(hours=1), "9:14", "Den", None).position == 600


def test_the_position_holds_while_paused_or_seeking() -> None:
    for play_state in ("paused", "seeking"):
        content = content_for(playing(play_state=play_state), NOW + timedelta(seconds=30), "9:14", "Den", None)
        assert isinstance(content, NpMedia) and content.position == 100
    assert content_for(playing(play_state="paused"), NOW, "9:14", "Den", None).paused


def test_media_content_carries_the_metadata_and_falls_back_for_a_missing_app_name() -> None:
    art = ArtInfo(1920, 1080, "#192a2f")
    content = content_for(playing(app_name=None, duration=None), NOW, "9:14", "Den", art)
    assert content == NpMedia(now="9:14", app="Apple TV", title="Woe’s Hollow", position=100.0, duration=None,
                              art=art)
