"""The island and the text template: where the capsule sits, what the text activity says, and the padding rule."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from director.activities.board import ActivityBoard
from director.activities.model import Activity
from director.card.header import source as header_source
from director.card.header.paint import paint_header
from director.card.header.shapes import T
from director.card.header.source import ActivityHeader
from director.card.header.tokens import FRAME, ISLAND_GAP, ISLAND_H, ISLAND_TOP, MARGIN, RESERVE
from director.ha import EntityData
from tests.island_padding import insets

TZ = ZoneInfo("America/New_York")
UTC = timezone.utc
# 9:14 PM, 10:30 PM and 12:14 AM in New York: the hour's width, and so the island's, differs.
TIMES = {"9:14": datetime(2026, 12, 7, 2, 14, tzinfo=UTC), "10:30": datetime(2026, 12, 7, 3, 30, tzinfo=UTC),
         "12:14": datetime(2026, 12, 7, 5, 14, tzinfo=UTC)}
OPENED = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)


def garage(title="Garage door open", subtitle="since_change", symbol="garage", when="open") -> Activity:
    return Activity(id="garage", name="Garage", enabled=True, entity="cover.garage",
                    template={"type": "text", "title": title, "subtitle": subtitle, "symbol": symbol},
                    active_when={"type": "ha_state", "entity_id": "cover.garage", "match": {"equals": when},
                                 "hold_after_min": 5, "max_min": None})


class Ha:
    def __init__(self, **entities: EntityData) -> None:
        self.data = {k.replace("__", "."): v for k, v in entities.items()}
        self.listeners: list = []

    def entity(self, entity_id):
        return self.data.get(entity_id)

    def add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)


def cover(state="open", changed=OPENED, **attrs) -> EntityData:
    return EntityData(state, MappingProxyType(attrs), changed)


def header(*activities: Activity, ha: Ha | None = None, clock: bool = True) -> ActivityHeader:
    ha = ha or Ha(cover__garage=cover())
    return ActivityHeader(TZ, ActivityBoard(lambda: tuple(activities), ha), clock)


def texts(pose) -> list[str]:
    return [p.s for p in pose.island.content.prims if isinstance(p, T)]


@pytest.mark.parametrize("symbol", ["garage", "bell", "cloud_rain"])
@pytest.mark.parametrize("clock", [True, False])
@pytest.mark.parametrize("at", TIMES)
def test_the_islands_ink_keeps_its_padding_at_every_hour_with_the_clock_on_and_off(at, clock, symbol) -> None:
    pose = header(garage(symbol=symbol), clock=clock).pose(TIMES[at] + timedelta(minutes=14), None)
    got = insets(pose.island)
    assert got.ok(), got


def test_a_long_title_and_subtitle_are_ellipsized_and_still_keep_the_end_padding() -> None:
    ha = Ha(cover__garage=cover(next_service="a very long description of the next scheduled service " * 4))
    long = garage(title="The garage door has been left open for a very long time now, again"[:60], subtitle="attribute:next_service")
    pose = header(long, ha=ha).pose(TIMES["10:30"], None)
    assert [s.endswith("…") for s in texts(pose)] == [True, True]
    assert insets(pose.island).ok()


def test_the_subtitle_can_be_the_time_since_the_change_an_attribute_or_the_state() -> None:
    now = OPENED + timedelta(minutes=14, seconds=20)
    ha = Ha(cover__garage=cover(note="Door 2"))
    for subtitle, shown in (("since_change", "Open for 14 min"), ("attribute:note", "Door 2"), ("state", "Open")):
        assert texts(header(garage(subtitle=subtitle), ha=ha).pose(now, None))[-1] == shown


def test_a_state_that_changed_seconds_ago_reads_just_now_and_one_that_held_for_hours_reads_hours() -> None:
    fresh = Ha(cover__garage=cover(changed=OPENED))
    assert texts(header(garage(), ha=fresh).pose(OPENED + timedelta(seconds=20), None))[-1] == "Open just now"
    assert texts(header(garage(), ha=fresh).pose(OPENED + timedelta(minutes=95), None))[-1] == "Open for 1 h 35 min"


def test_without_a_last_changed_the_since_subtitle_is_just_the_state() -> None:
    ha = Ha(cover__garage=cover(changed=None))
    assert texts(header(garage(), ha=ha).pose(TIMES["9:14"], None))[-1] == "Open"


def test_with_an_island_the_clock_docks_and_the_island_fills_the_row_after_the_clock_slot() -> None:
    from director.card.header.clock import clock_slot

    now = TIMES["9:14"]
    pose = header(garage()).pose(now, None)
    assert pose.clock is not None and pose.clock.x == MARGIN and pose.clock.anchor == "l"
    geo = pose.island.geometry
    assert geo.x0 == MARGIN + clock_slot(now, TZ).width + ISLAND_GAP and geo.x1 == FRAME - MARGIN
    assert (geo.top, geo.h) == (ISLAND_TOP, ISLAND_H)


def test_the_island_is_narrower_at_ten_because_the_hour_gains_a_digit() -> None:
    nine = header(garage()).pose(TIMES["9:14"], None).island.geometry
    ten = header(garage()).pose(TIMES["10:30"], None).island.geometry
    assert ten.x0 > nine.x0 and ten.x1 == nine.x1


def test_with_the_clock_off_the_island_spans_margin_to_margin_and_there_is_no_clock() -> None:
    pose = header(garage(), clock=False).pose(TIMES["9:14"], None)
    assert pose.clock is None
    assert (pose.island.geometry.x0, pose.island.geometry.x1) == (MARGIN, FRAME - MARGIN)


def test_with_no_active_activity_the_clock_is_centred_and_there_is_no_island() -> None:
    pose = header(garage(when="closed")).pose(TIMES["9:14"], None)
    assert pose.island is None and pose.clock.anchor == "m"


def test_an_activity_whose_template_cannot_be_drawn_yet_is_skipped_for_the_next_one() -> None:
    rain = Activity(id="rain", name="Rain", enabled=True, entity="cover.garage", template={"type": "rain"})
    pose = header(rain, garage()).pose(TIMES["9:14"], None)
    assert texts(pose)[0] == "Garage door open"


def test_a_template_that_fails_to_draw_leaves_the_clock_and_no_island(monkeypatch) -> None:
    def broken(*_):
        raise ValueError("bad value")

    monkeypatch.setitem(header_source.RENDERERS, "text", broken)
    pose = header(garage()).pose(TIMES["9:14"], None)
    assert pose.island is None and pose.clock is not None


@pytest.mark.parametrize("mode", ["RGB", "RGBA"])
def test_the_island_is_opaque_over_bright_art_and_leaves_the_row_outside_it_alone(mode) -> None:
    bright = (250, 250, 250) if mode == "RGB" else (250, 250, 250, 255)
    base = Image.new(mode, (FRAME, FRAME), bright)
    pose = header(garage()).pose(TIMES["9:14"], None)
    out = paint_header(base, pose)
    geo = pose.island.geometry
    y = round(geo.cy)
    assert out.getpixel((round(geo.x1) - 10, y))[:3] == (0, 0, 0)  # inside the right end cap, past the content
    assert out.getpixel((round(geo.x0) + 5, ISLAND_TOP - 4))[:3] == (250, 250, 250)  # above the capsule: untouched
    assert out.crop((0, RESERVE, FRAME, FRAME)).tobytes() == base.crop((0, RESERVE, FRAME, FRAME)).tobytes()


# ---- the text template two at once ------------------------------------------------------------------------------

from director.activities.logos import NO_LOGOS  # noqa: E402
from director.card.fonts import SEMIBOLD  # noqa: E402
from director.card.header.island import Geometry  # noqa: E402
from director.card.header.pair import title_floor  # noqa: E402
from director.card.header.templates import TEMPLATES  # noqa: E402
from director.card.header.tokens import (  # noqa: E402
    C_GAP, C_LEAD, C_SYMBOL, C_TRAIL, C_VALUE, P_BODY, P_EDGE, P_TITLE,
)
from director.card.header.type import measure  # noqa: E402

NOW = OPENED + timedelta(minutes=14)


def test_a_text_compact_shows_its_symbol_and_state_then_the_symbol_alone() -> None:
    tiers = TEMPLATES["text"].compact(garage(symbol="bell"), cover(), NOW, TZ, NO_LOGOS)
    assert [t.has_value for t in tiers] == [True, False]
    assert tiers[0].w == C_LEAD + C_SYMBOL + C_GAP + measure("Open", C_VALUE, SEMIBOLD) + C_TRAIL
    assert tiers[1].w == ISLAND_H
    drawn = tiers[0].draw(Geometry(700.0, 700.0 + tiers[0].w))
    assert [p.s for p in drawn.prims if isinstance(p, T)] == ["Open"]


def test_a_text_primary_in_a_pair_drops_its_symbol_and_steps_its_type_down() -> None:
    form = TEMPLATES["text"].pair(garage(), cover(), NOW, TZ, NO_LOGOS)
    title, detail = measure("Garage door open", P_TITLE, SEMIBOLD), measure("Open for 14 min", P_BODY, SEMIBOLD)
    assert form.need == 2 * P_EDGE + max(title, detail)
    assert form.floor == 2 * P_EDGE + max(title_floor("Garage door open", P_TITLE), detail)
    drawn = form.draw(Geometry(300.0, 300.0 + form.need))
    assert all(isinstance(p, T) for p in drawn.prims)
    assert [(p.s, p.px, p.x) for p in drawn.prims] == [("Garage door open", P_TITLE, 348.0),
                                                      ("Open for 14 min", P_BODY, 348.0)]


def test_a_text_primary_squeezed_to_its_floor_ellipsizes_its_title() -> None:
    form = TEMPLATES["text"].pair(garage(), cover(), NOW, TZ, NO_LOGOS)
    drawn = form.draw(Geometry(300.0, 300.0 + form.floor))
    assert [p.s for p in drawn.prims if isinstance(p, T)][0].endswith("…")


# ---- two at once: the header's two islands ----------------------------------------------------------------------

import logging  # noqa: E402

from director.activities.select import Selected  # noqa: E402
from director.card.header.clock import clock_slot  # noqa: E402
from director.card.header.source import HeaderKey  # noqa: E402
from director.card.header.tokens import PAIR_GAP  # noqa: E402


def door(symbol="bell") -> Activity:
    return Activity(id="door", name="Door", enabled=True, entity="binary_sensor.door",
                    template={"type": "text", "title": "Front door open", "subtitle": "state", "symbol": symbol},
                    active_when={"type": "ha_state", "entity_id": "binary_sensor.door", "match": {"equals": "on"},
                                 "hold_after_min": 5, "max_min": None})


def both() -> Ha:
    return Ha(cover__garage=cover(), binary_sensor__door=cover("on"))


def test_two_active_activities_show_as_a_pair_beside_the_docked_clock() -> None:
    now = TIMES["9:14"]
    pose = header(garage(), door(), ha=both()).pose(now, None)
    assert pose.clock is not None and pose.clock.anchor == "l" and pose.clock.x == MARGIN
    primary, compact = pose.island.geometry, pose.compact.geometry
    assert primary.x0 == MARGIN + clock_slot(now, TZ).width + ISLAND_GAP
    assert compact.x1 == FRAME - MARGIN and compact.x0 - primary.x1 == PAIR_GAP
    assert (compact.top, compact.h) == (ISLAND_TOP, ISLAND_H)
    assert (pose.island.key, pose.compact.key) == ("garage", "door")


def test_with_the_clock_off_the_pair_sits_against_the_right_margin_at_its_natural_width() -> None:
    pose = header(garage(), door(), ha=both(), clock=False).pose(TIMES["9:14"], None)
    assert pose.clock is None
    assert pose.compact.geometry.x1 == FRAME - MARGIN and pose.island.geometry.x0 > MARGIN


def test_one_active_activity_has_no_compact_and_todays_key() -> None:
    h = header(garage(), door(), ha=Ha(cover__garage=cover(), binary_sensor__door=cover("off")))
    pose = h.pose(TIMES["9:14"], None)
    assert pose.compact is None
    key = h.key(TIMES["9:14"])
    assert key == HeaderKey(Selected(garage(), cover())) and h.shown(key) == "garage"


def test_a_pair_shows_both_activities_so_a_change_of_either_is_a_transition() -> None:
    h = header(garage(), door(), ha=both())
    assert h.shown(h.key(TIMES["9:14"])) == ("garage", "door")


def test_a_compact_that_fails_to_draw_leaves_the_primary_alone_and_says_so(monkeypatch, caplog) -> None:
    from director.card.header.templates import TEMPLATES, Template

    def broken(*_):
        raise ValueError("bad value")

    text = TEMPLATES["text"]
    monkeypatch.setitem(TEMPLATES, "text", Template(text.content, text.pair, broken))
    caplog.set_level(logging.WARNING)
    pose = header(garage(), door(), ha=both()).pose(TIMES["9:14"], None)
    assert pose.compact is None and pose.island.key == "garage" and pose.island.geometry.x1 == FRAME - MARGIN
    assert any("door" in r.getMessage() for r in caplog.records)


def test_a_primary_that_fails_to_draw_leaves_no_islands(monkeypatch) -> None:
    from director.card.header.templates import TEMPLATES, Template

    def broken(*_):
        raise ValueError("bad value")

    text = TEMPLATES["text"]
    monkeypatch.setitem(TEMPLATES, "text", Template(text.content, broken, text.compact))
    pose = header(garage(), door(), ha=both()).pose(TIMES["9:14"], None)
    assert pose.island is None and pose.compact is None and pose.clock.anchor == "m"


def test_the_pair_paints_both_islands_over_the_band() -> None:
    base = Image.new("RGB", (FRAME, FRAME), (250, 250, 250))
    pose = header(garage(), door(), ha=both()).pose(TIMES["9:14"], None)
    out = paint_header(base, pose)
    for geo in (pose.island.geometry, pose.compact.geometry):
        assert out.getpixel((round(geo.x1) - 10, round(geo.cy)))[:3] == (0, 0, 0)
    gap = round(pose.island.geometry.x1 + PAIR_GAP / 2)
    assert out.getpixel((gap, round(pose.island.geometry.cy)))[:3] == (250, 250, 250)
