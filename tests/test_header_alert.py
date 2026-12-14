"""The alert template: the top alert's event with a "+N" for the rest, when it runs, and its colour by severity."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import MappingProxyType

import pytest

from director.activities.board import ActivityBoard
from director.activities.model import Activity
from director.activities.router import EntityRouter
from director.card.header.glyphs import symbol_prims
from director.card.header.shapes import P, T
from director.card.header.source import ActivityHeader
from director.card.header.templates import RENDERERS
from director.card.header.tokens import ORANGE, RED
from director.card.layout import GOLD
from director.ha import EntityData
from tests.island_padding import insets
from tests.test_header_island import TIMES, TZ, Ha, header

# 2026-12-14 6:00 PM in New York, a Monday.
NOW = datetime(2026, 12, 14, 23, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def at_local(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=TZ)


def wire(event="Wind Advisory", severity="Moderate", onset=None, ends=None, id=None) -> dict:
    iso = lambda t: None if t is None else t.isoformat()
    return {"id": id or event, "event": event, "severity": severity, "headline": None,
            "onset": iso(onset if onset is not None else NOW - HOUR),
            "ends": iso(ends if ends is not None else at_local(15, 4)), "sent": None}


def activity(floor="Moderate") -> Activity:
    return Activity(id="weather-alerts", name="Weather alerts", enabled=True, entity="nws.alerts",
                    template={"type": "alert", "min_severity": floor})


def pose(*alerts: dict, floor="Moderate", now=NOW, clock=True):
    ha = Ha(nws__alerts=EntityData(str(len(alerts)), MappingProxyType({"alerts": list(alerts)})))
    return header(activity(floor), ha=ha, clock=clock).pose(now, None)


def strings(p) -> list[str]:
    return [x.s for x in p.island.content.prims if isinstance(x, T)]


def test_the_alert_template_is_drawable() -> None:
    assert "alert" in RENDERERS


def test_the_title_is_the_top_alerts_event_and_the_subtitle_says_until_when() -> None:
    title, sub = strings(pose(wire()))
    assert (title, sub) == ("Wind Advisory", "until Tue 4 AM")


def test_the_top_alert_is_the_most_severe_and_others_at_the_floor_add_a_count() -> None:
    p = pose(wire("Wind Advisory"), wire("Flood Warning", "Severe"), wire("Frost Advisory", "Minor"),
             wire("Heat Advisory", "Moderate"))
    assert strings(p)[0] == "Flood Warning +2"  # the Minor one is below the floor


def test_a_lower_floor_counts_more_alerts() -> None:
    p = pose(wire("Wind Advisory"), wire("Frost Advisory", "Minor"), floor="Minor")
    assert strings(p)[0] == "Wind Advisory +1"


def test_an_ended_alert_is_not_counted() -> None:
    p = pose(wire("Wind Advisory"), wire("Fog", ends=NOW - HOUR))
    assert strings(p)[0] == "Wind Advisory"


def test_a_long_event_is_ellipsized_but_the_count_stays_visible() -> None:
    p = pose(wire("Extreme Wind Warning With A Very Long Descriptive Event Name Indeed", "Severe"), wire("B"))
    title = strings(p)[0]
    assert "…" in title and title.endswith(" +1")
    assert insets(p.island).ok()


def test_the_subtitle_is_from_when_the_alert_has_not_begun() -> None:
    soon = wire(onset=at_local(14, 21), ends=at_local(15, 4))  # 9 PM tonight
    assert strings(pose(soon))[1] == "from 9 PM"
    tomorrow = wire(onset=at_local(15, 6, 30), ends=at_local(15, 18))
    assert strings(pose(tomorrow))[1] == "from Tue 6:30 AM"


def test_the_subtitle_is_until_when_the_alert_is_in_effect_with_the_weekday_only_off_today() -> None:
    today = wire(ends=at_local(14, 22))
    assert strings(pose(today))[1] == "until 10 PM"
    later = wire(ends=at_local(16, 4, 15))
    assert strings(pose(later))[1] == "until Wed 4:15 AM"


def test_the_day_is_the_home_zones_not_utc() -> None:
    # 10 PM Monday in New York is already Tuesday in UTC: it is still "today" here.
    assert strings(pose(wire(ends=at_local(14, 22, 30))))[1] == "until 10:30 PM"


def test_an_alert_with_no_end_has_no_subtitle() -> None:
    p = pose({**wire(), "ends": None})
    assert strings(p) == ["Wind Advisory"]
    assert insets(p.island).ok()


@pytest.mark.parametrize("severity,accent", [("Extreme", RED), ("Severe", RED), ("Moderate", ORANGE),
                                              ("Minor", GOLD), ("Unknown", GOLD)])
def test_the_accent_follows_the_top_alerts_severity(severity, accent) -> None:
    got = pose(wire(severity=severity), floor="Unknown")
    assert got.island.content.keyline == accent
    triangle = [x for x in got.island.content.prims if isinstance(x, P) and x.color == accent]
    assert triangle, "the warning triangle is drawn in the accent"


def test_the_warning_glyph_is_a_filled_triangle_with_a_cut_out_mark() -> None:
    prims = symbol_prims("warning", 100, 100, 60, "#ff4245", "#000000", "#f3f3f3", "#0091ff")
    assert any(isinstance(x, P) and x.color == "#ff4245" for x in prims)
    assert any(getattr(x, "color", None) == "#000000" for x in prims)


@pytest.mark.parametrize("clock", [True, False])
@pytest.mark.parametrize("at", TIMES)
def test_the_islands_padding_holds_at_every_hour_with_the_clock_on_and_off(at, clock) -> None:
    p = pose(wire("Severe Thunderstorm Warning", "Severe", ends=TIMES[at] + 3 * HOUR), wire("B", ends=TIMES[at] + HOUR),
             now=TIMES[at], clock=clock)
    assert insets(p.island).ok()


def test_an_alert_activity_reaches_the_island_through_the_router() -> None:
    nws = Ha(nws__alerts=EntityData("1", MappingProxyType({"alerts": [wire("Dense Fog Advisory", "Minor")]})))
    router = EntityRouter(Ha(), {"nws": nws})
    got = ActivityHeader(TZ, ActivityBoard(lambda: (activity("Minor"),), router)).pose(NOW, None)
    assert strings(got)[0] == "Dense Fog Advisory"
