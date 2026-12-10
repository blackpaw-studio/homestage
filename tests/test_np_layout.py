"""The Now Playing card layout (v2): parity with the design's type-spec, and the invariants."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from director.card.layout import TEXT, TEXT2, Dot, Rect, Text
from director.card.np_layout import (
    FRAME,
    MARGIN,
    Art,
    ArtInfo,
    Bleed,
    Glow,
    Icon,
    IconInfo,
    Scrim,
    NpIdle,
    NpMedia,
    content_for,
    hero_and_detail,
    idle_line,
    layout_now_playing,
)
from director.card.np_crop import PORTRAIT_CROP_BIAS
from director.card.np_render import metrics
from director.now_playing_state import NpState

MEASURE, CAP = metrics(2.0)  # the design's paint scale: 2x at 1088
ART = {"tv": ArtInfo(1920, 1080, "#192a2f"), "music": ArtInfo(1200, 1200, "#341b14"),
       "long": ArtInfo(1920, 1080, "#262b1c")}
TV = NpMedia(now="9:14", app="Apple TV+", title="Woe’s Hollow", series="Severance", season=2, episode=4,
             position=23 * 60 + 14, duration=41 * 60 + 2, art=ART["tv"])
# v2's five states, as card content (still the layout's edge cases).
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
        elif isinstance(op, (Rect, Art, Bleed)):
            assert 0 <= op.x and op.x + op.w <= FRAME + 1e-9 and 0 <= op.y and op.y + op.h <= FRAME, op


@pytest.mark.parametrize("case", [k for k, v in EDGE_CASES.items() if isinstance(v, NpMedia)])
def test_the_clock_is_drawn_whole_centred_at_the_top(case: str) -> None:
    clocks = [op for op in texts(EDGE_CASES[case]) if op.base == 121]
    assert [(op.s, op.x, op.align, op.size, op.weight) for op in clocks] == [("9:14", FRAME / 2, "center", 84, 600)]


def test_a_long_episode_title_is_cut_but_the_season_and_episode_stay() -> None:
    detail = [op for op in texts(STATES["long"]) if op.base == 900]
    assert [op.s for op in detail[:2]] == ["S3 · E11", "  "]
    assert detail[2].s.startswith("The Night") and detail[2].s.endswith("…") and detail[2].color == TEXT
    assert detail[0].color == TEXT2 and detail[0].size == detail[2].size == 44


def test_detail_runs_sit_end_to_end_on_one_baseline() -> None:
    for content in (TV, NpMedia(**{**TV.__dict__, "art": None})):
        runs = [op for op in texts(content) if op.s in ("S2 · E4", "  ", "Woe’s Hollow")]
        assert len(runs) == 3 and len({op.base for op in runs}) == 1
        for a, b in zip(runs, runs[1:]):
            assert abs(a.x + MEASURE(a.s, a.size, a.weight) - b.x) <= 1  # 1 px: each run's x is rounded


def test_the_hero_sits_forty_px_above_the_detail_cap_with_art() -> None:
    ops = texts(TV)
    detail = next(op for op in ops if op.s == "S2 · E4")
    hero = next(op for op in ops if op.s == "Severance")
    assert detail.base == 900 and hero.base == 900 - CAP(detail.size, 600) - 40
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


def test_an_episode_without_its_own_title_spells_out_season_and_episode() -> None:
    for art in (ART["tv"], None):
        for title in (None, "Severance"):
            content = NpMedia(**{**TV.__dict__, "title": title, "art": art})
            runs = [op.s for op in texts(content)]
            assert "Severance" in runs and "Season 2 · Episode 4" in runs, (art, title)


DS9 = "Star Trek: Deep Space Nine"
HERO_STATES = {
    "title-only": NpMedia(now="9:14", app="Example+", title=DS9, media_type="video"),
    "partial": NpMedia(now="9:14", app="Example+", title="Cardassians", series=DS9, media_type="video"),
    "season": NpMedia(now="9:14", app="Example+", title="Cardassians", series=DS9, season=2, media_type="video"),
    "full": NpMedia(now="9:14", app="Example+", title="Cardassians", series=DS9, season=2, episode=5,
                    media_type="video"),
}


@pytest.mark.parametrize("art", [ART["tv"], None])
def test_the_hero_never_changes_as_metadata_arrives(art) -> None:
    heroes = set()
    for content in HERO_STATES.values():
        ops = texts(NpMedia(**{**content.__dict__, "art": art, "duration": 2731, "position": 760}))
        heroes.add(tuple((op.s, op.size) for op in ops if op.weight == 700))
    assert len(heroes) == 1 and any(text.startswith("Star Trek") for text, _ in heroes.pop())


@pytest.mark.parametrize(("content", "hero", "detail"), [
    (HERO_STATES["full"], DS9, [("S2 · E5", TEXT2), ("  ", TEXT2), ("Cardassians", TEXT)]),
    (HERO_STATES["season"], DS9, [("Season 2", TEXT2), ("  ", TEXT2), ("Cardassians", TEXT)]),
    (HERO_STATES["partial"], DS9, [("Cardassians", TEXT)]),
    (HERO_STATES["title-only"], DS9, []),
    (NpMedia(now="9:14", app="Example+", series=DS9, season=2, episode=5), DS9, [("Season 2 · Episode 5", TEXT2)]),
    (NpMedia(now="9:14", app="Example+", title="Cardassians", series=DS9, episode=5), DS9,
     [("E5", TEXT2), ("  ", TEXT2), ("Cardassians", TEXT)]),
    (NpMedia(now="9:14", app="Example+", title="Metropolis", album="Restored", media_type="video"), "Metropolis", []),
    (NpMedia(now="9:14", app="Music", title="Glass Horizon", artist="The Quiet Hours", album="Low Tide",
             media_type="music"), "Glass Horizon", [("The Quiet Hours · Low Tide", TEXT2)]),
    (NpMedia(now="9:14", app="Music", title="Glass Horizon", artist="The Quiet Hours"), "Glass Horizon",
     [("The Quiet Hours", TEXT2)]),
    (NpMedia(now="9:14", app="Example+"), "Example+", []),
])
def test_hero_and_detail(content: NpMedia, hero: str, detail: list) -> None:
    assert hero_and_detail(content) == (hero, detail)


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
    content = content_for(playing(app_name=None, duration=None, media_type="tv"), NOW, "9:14", "Den", art)
    assert content == NpMedia(now="9:14", app="Apple TV", title="Woe’s Hollow", position=100.0, duration=None,
                              art=art, app_id="com.apple.TVWatchList", media_type="tv")


# ---- artwork (v3) ---------------------------------------------------------------------------


def static_of(content: NpMedia) -> tuple:
    return layout_now_playing(content, MEASURE, CAP).static


def hero_top(content: NpMedia) -> float:
    hero = [op for op in texts(content) if op.weight == 700]
    return min(op.base for op in hero) - CAP(hero[0].size, 700)


def test_a_portrait_poster_bleeds_across_the_whole_frame_with_only_its_foot_faded() -> None:
    poster = NpMedia(**{**TV.__dict__, "art": ArtInfo(800, 1200, "#2c1b26")})
    ops = static_of(poster)
    assert not [op for op in ops if isinstance(op, Art)]
    (bleed,) = [op for op in ops if isinstance(op, Bleed)]
    assert (bleed.x, bleed.y, bleed.w, bleed.h) == (0, 0, FRAME, FRAME)
    assert bleed.crop_top == PORTRAIT_CROP_BIAS
    assert bleed.fade[1] - bleed.fade[0] == 340
    assert Scrim(0, 200, 0.72, 0.0) in ops  # the top scrim keeps the clock legible over the poster


def test_a_poster_is_fully_faded_out_above_the_app_row() -> None:
    poster = NpMedia(**{**TV.__dict__, "art": ArtInfo(800, 1200, "#2c1b26"), "icon": BLUE})
    (bleed,) = [op for op in static_of(poster) if isinstance(op, Bleed)]
    icon, _ = icon_and_name(poster)
    assert bleed.fade[1] <= icon.y  # no poster under the grey app name, which has no scrim over the art


@pytest.mark.parametrize(("w", "h"), [(1300, 1000), (4, 3), (16, 9), (21, 9)])
def test_landscape_art_from_1_3_to_1_bleeds_across_the_top(w: int, h: int) -> None:
    content = NpMedia(**{**TV.__dict__, "art": ArtInfo(w, h, "#192a2f")})
    (art,) = [op for op in static_of(content) if isinstance(op, Art)]
    assert (art.x, art.y, art.w, art.h, art.r, art.shadow) == (0, 0, FRAME, 660, 0, None)
    assert art.fade[1] - art.fade[0] == 240 and art.fade[1] <= 660


@pytest.mark.parametrize(("w", "h"), [(1290, 1000), (1, 1), (9, 10)])
def test_near_square_art_is_a_centred_tile_from_176(w: int, h: int) -> None:
    content = NpMedia(**{**TV.__dict__, "art": ArtInfo(w, h, "#192a2f")})
    (art,) = [op for op in static_of(content) if isinstance(op, Art)]
    assert art.y == 176 and art.r == 24 and art.shadow is not None and art.fade is None
    assert abs(art.x + art.w / 2 - FRAME / 2) <= 0.5
    assert not [op for op in static_of(content) if isinstance(op, Bleed)]


# ---- app row, glow (v3) ---------------------------------------------------------------------

BLUE = IconInfo(glow="#1e2b5c")


def icon_and_name(content: NpMedia) -> tuple[Icon, Text]:
    ops = static_of(content)
    (icon,) = [op for op in ops if isinstance(op, Icon)]
    name = next(op for op in ops if isinstance(op, Text) and op.s == content.app)
    return icon, name


def test_with_art_the_app_row_is_a_52_px_icon_then_the_name_at_44_above_the_hero() -> None:
    content = NpMedia(**{**TV.__dict__, "icon": BLUE})
    icon, name = icon_and_name(content)
    assert (icon.x, icon.side) == (MARGIN, 52) and icon.y + 52 == hero_top(content) - 36
    assert (name.x, name.size, name.weight, name.color) == (MARGIN + 52 + 18, 44, 600, TEXT2)
    assert name.base == round(icon.y + 26 + CAP(44, 600) / 2)  # centred on the icon


def test_without_art_the_app_row_is_a_136_px_icon_then_the_name_at_56_and_a_glow() -> None:
    content = NpMedia(**{**STATES["noart"].__dict__, "icon": BLUE})
    ops = static_of(content)
    assert ops[0] == Glow("#1e2b5c")  # painted first, under everything
    icon, name = icon_and_name(content)
    assert (icon.x, icon.side) == (MARGIN, 136)
    assert (name.x, name.size, name.weight, name.color) == (MARGIN + 136 + 32, 56, 600, TEXT2)
    hero = next(op for op in texts(content) if op.s == "Harbor Lights")
    assert hero.size == 152 and hero.base == round(icon.y + 136 + 64 + CAP(152, 700))  # text bases are whole px
    detail = [op for op in static_of(content) if isinstance(op, Text) and hero.base < op.base < 956]  # above the bar
    assert {op.size for op in detail} == {64}
    # the block (icon top to detail baseline) is centred between the clock's foot and the bar's air
    top_limit, bottom_limit = 121 + 40, 956 - 56
    assert abs((icon.y - top_limit) - (bottom_limit - max(op.base for op in detail))) <= 1


def test_no_art_hero_ladders_are_152_136_120_then_two_lines_of_120_108_96() -> None:
    long = NpMedia(**{**STATES["long"].__dict__, "art": None, "icon": BLUE})
    sizes = {op.size for op in texts(long) if op.weight == 700}
    assert sizes <= {152, 136, 120, 108, 96}
    hero_lines = [op for op in texts(long) if op.weight == 700]
    assert len(hero_lines) == 2 and sizes <= {120, 108, 96}


def test_a_missing_icon_draws_no_icon_op_and_the_name_stands_alone_at_the_margin() -> None:
    for state in ("noart", "tv"):
        content = NpMedia(**{**STATES[state].__dict__, "icon": None})
        ops = static_of(content)
        assert not [op for op in ops if isinstance(op, Icon)]
        assert not [op for op in ops if isinstance(op, Rect)]  # v2's grey tile is gone too
        name = next(op for op in ops if isinstance(op, Text) and op.s == content.app)
        assert name.x == MARGIN


def test_a_missing_icon_keeps_the_rows_height_and_a_neutral_glow_without_art() -> None:
    plain = NpMedia(**{**STATES["noart"].__dict__, "icon": None})
    with_icon = NpMedia(**{**STATES["noart"].__dict__, "icon": BLUE})
    ops = static_of(plain)
    assert isinstance(ops[0], Glow) and len({ops[0].color[1:3], ops[0].color[3:5], ops[0].color[5:7]}) == 1
    name = next(op for op in ops if isinstance(op, Text) and op.s == plain.app)
    assert name.base == icon_and_name(with_icon)[1].base  # the block does not move when the icon is missing


def test_with_art_there_is_no_glow() -> None:
    assert not [op for op in static_of(NpMedia(**{**TV.__dict__, "icon": BLUE})) if isinstance(op, Glow)]
