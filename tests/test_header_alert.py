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


def test_the_top_alert_is_the_most_severe_and_the_title_says_its_place_among_those_at_the_floor() -> None:
    p = pose(wire("Wind Advisory"), wire("Flood Warning", "Severe"), wire("Frost Advisory", "Minor"),
             wire("Heat Advisory", "Moderate"))
    assert strings(p)[0] == "Flood Warning 1/3"  # the Minor one is below the floor


def test_a_lower_floor_takes_in_more_alerts() -> None:
    p = pose(wire("Wind Advisory"), wire("Frost Advisory", "Minor"), floor="Minor")
    assert strings(p)[0] == "Wind Advisory 1/2"


def test_an_ended_alert_is_not_counted() -> None:
    p = pose(wire("Wind Advisory"), wire("Fog", ends=NOW - HOUR))
    assert strings(p)[0] == "Wind Advisory"


def test_a_long_event_is_ellipsized_but_its_place_stays_visible() -> None:
    p = pose(wire("Extreme Wind Warning With A Very Long Descriptive Event Name Indeed", "Severe"), wire("B"))
    title = strings(p)[0]
    assert "…" in title and title.endswith(" 1/2")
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


# ---- two at once ------------------------------------------------------------------------------------------------

from director.activities.logos import NO_LOGOS  # noqa: E402
from director.card.header.island import Geometry  # noqa: E402
from director.card.header.templates import TEMPLATES  # noqa: E402
from director.card.header.templates.alert import short_hazard  # noqa: E402
from director.card.header.tokens import ISLAND_H, LABEL, P_SYMBOL  # noqa: E402
from director.activities.alert_rotation import AlertTurn  # noqa: E402
from director.card.header.motion import MotionTracker  # noqa: E402
from director.activities.alerts import alert_list, ordered  # noqa: E402


@pytest.mark.parametrize("event,short", [
    ("Winter Storm Warning", "Storm"), ("Wind Advisory", "Wind"), ("High Wind Warning", "Wind"),
    ("Flash Flood Watch", "Flood"), ("Coastal Flood Statement", "Flood"), ("Excessive Heat Warning", "Heat"),
    ("Dense Fog Advisory", "Fog"), ("Wind Chill Advisory", "Cold"), ("Extreme Cold Warning", "Cold"),
    ("Red Flag Warning", "Fire"), ("Severe Thunderstorm Warning", "T-storm"), ("Lake Effect Snow Warning", "Snow"),
    ("Special Weather Statement", "Weather"), ("Tornado Warning", "Tornado"), ("Hurricane Warning", "Hurricane"),
    ("Tsunami Warning", "Tsunami"), ("Civil Danger Emergency", "Danger"), ("Air Quality Alert", "Air"),
    ("Rip Current Statement", "Rip"), ("Small Craft Advisory", "Marine"), ("Fire Weather Watch", "Fire"),
    ("Cold Weather Advisory", "Cold"), ("Severe Weather Statement", "Severe"), ("Hurricane Local Statement", "Hurricane"),
    ("Hydrologic Outlook", "Flood"),
])
def test_the_short_hazard_drops_the_significance_then_maps_or_keeps_the_last_word(event, short) -> None:
    assert short_hazard(event) == short


def _entity(*alerts: dict):
    return EntityData(str(len(alerts)), MappingProxyType({"alerts": list(alerts)}))


def test_an_alert_compact_is_the_triangle_in_the_severity_colour_and_the_short_hazard_then_the_triangle() -> None:
    tiers = TEMPLATES["alert"].compact(activity(), _entity(wire("Winter Storm Warning", "Severe")), NOW, TZ, NO_LOGOS)
    assert [t.has_value for t in tiers] == [True, False] and tiers[1].w == ISLAND_H
    drawn = tiers[0].draw(Geometry(700.0, 700.0 + tiers[0].w))
    words = [p for p in drawn.prims if isinstance(p, T)]
    assert [(t.s, t.color) for t in words] == [("Storm", LABEL)]
    assert drawn.keyline == RED and any(isinstance(p, P) and p.color == RED for p in drawn.prims)


def test_an_alert_primary_keeps_its_triangle_and_its_whole_title_with_its_place() -> None:
    form = TEMPLATES["alert"].pair(activity(), _entity(wire(), wire("Flood Watch", id="b")), NOW, TZ, NO_LOGOS)
    assert form.floor == form.need
    drawn = form.draw(Geometry(300.0, 300.0 + form.need))
    assert [p.s for p in drawn.prims if isinstance(p, T)] == ["Wind Advisory 1/2", "until Tue 4 AM"]
    tri = [p for p in drawn.prims if isinstance(p, P) and p.color == ORANGE]
    assert tri and min(x for p in tri for x, _ in p.pts) >= 300.0 + 48 - 0.5
    assert max(x for p in tri for x, _ in p.pts) <= 300.0 + 48 + P_SYMBOL + 0.5


def test_an_alert_primary_squeezed_past_its_floor_keeps_its_place() -> None:
    form = TEMPLATES["alert"].pair(activity(), _entity(wire(), wire("Flood Watch", id="b")), NOW, TZ, NO_LOGOS)
    title = [p.s for p in form.draw(Geometry(300.0, 300.0 + form.need - 80)).prims if isinstance(p, T)][0]
    assert title.endswith("… 1/2")


# ---- taking turns -----------------------------------------------------------------------------------------------

SEVERAL = (wire("Flood Warning", "Severe"), wire("Fog"),
           wire("Extreme Wind Warning With A Very Long Event Name", ends=NOW + HOUR, onset=NOW - 2 * HOUR))


def _turn(at: int, *alerts: dict) -> AlertTurn:
    return AlertTurn(ordered(alert_list({"alerts": list(alerts)})), at)


def _words(content) -> list[str]:
    return [p.s for p in content.prims if isinstance(p, T)]


def _lone(turn: AlertTurn):
    return TEMPLATES["alert"].content(activity(), _entity(*SEVERAL), Geometry(300.0), NOW, TZ, NO_LOGOS, turn)


def _primary(turn: AlertTurn):
    return TEMPLATES["alert"].pair(activity(), _entity(*SEVERAL), NOW, TZ, NO_LOGOS, turn)


def test_the_island_draws_the_alert_whose_turn_it_is_with_its_place_and_colour() -> None:
    drawn = [_lone(_turn(at, *SEVERAL)) for at in range(3)]
    assert [_words(c)[0].rsplit(" ", 1)[1] for c in drawn] == ["1/3", "2/3", "3/3"]
    assert [_words(c)[0].split()[0] for c in drawn] == ["Flood", "Fog", "Extreme"]
    assert [c.keyline for c in drawn] == [RED, ORANGE, ORANGE]
    assert _words(drawn[2])[1] == "until 7 PM"


def test_a_pairs_primary_is_as_wide_as_the_widest_alert_whichever_is_on_show() -> None:
    forms = [_primary(_turn(at, *SEVERAL)) for at in range(3)]
    assert len({(f.need, f.floor) for f in forms}) == 1
    for at, form in enumerate(forms):
        title = _words(form.draw(Geometry(20.0, 20.0 + form.need)))[0]
        assert title.endswith(f" {at + 1}/3") and "…" not in title


def test_the_compact_is_the_top_alert_however_the_others_take_turns() -> None:
    drawn = TEMPLATES["alert"].compact(activity(), _entity(*SEVERAL), NOW, TZ, NO_LOGOS)[0]
    content = drawn.draw(Geometry(700.0, 700.0 + drawn.w))
    assert _words(content) == ["Flood"] and content.keyline == RED


def test_reissued_copies_of_one_alert_have_no_place_in_the_title() -> None:
    p = pose(wire("Wind Advisory", id="a"), wire("Wind Advisory", id="b"))
    assert strings(p)[0] == "Wind Advisory"


def test_an_alert_activity_that_goes_away_and_returns_starts_at_the_top() -> None:
    both = (wire("Flood Warning", "Severe"), wire("Wind Advisory"))
    ha = Ha(nws__alerts=_entity(*both))
    head = header(activity(), ha=ha)
    later = lambda s: NOW + timedelta(seconds=s)
    title = lambda s: strings(head.pose(later(s), None))[0]
    assert (title(0), title(10)) == ("Flood Warning 1/2", "Wind Advisory 2/2")
    ha.data["nws.alerts"] = _entity()
    assert head.pose(later(12), None).island is None
    ha.data["nws.alerts"] = _entity(*both)
    assert (title(14), title(23), title(24)) == ("Flood Warning 1/2", "Flood Warning 1/2", "Wind Advisory 2/2")


def _tracked(before: tuple[dict, ...], after: tuple[dict, ...]):
    """What a header and its motion paint at NOW over `before`, then a second later over `after`."""
    ha = Ha(nws__alerts=_entity(*before))
    head, tracker = header(activity(), ha=ha), MotionTracker()
    first = tracker.pose(head.pose(NOW, None), 0.0)
    ha.data["nws.alerts"] = _entity(*after)
    return first, tracker.pose(head.pose(NOW + timedelta(seconds=1), None), 1.0), tracker


@pytest.mark.parametrize("change,title,sub,accent", [
    ({"ends": at_local(14, 22)}, "Wind Advisory", "until 10 PM", ORANGE),
    ({"onset": at_local(14, 21)}, "Wind Advisory", "from 9 PM", ORANGE),
    ({"severity": "Severe"}, "Wind Advisory", "until Tue 4 AM", RED),
], ids=("end", "onset", "severity"))
def test_a_lone_alert_that_is_updated_is_repainted_where_it_is(change, title, sub, accent) -> None:
    onset, ends = change.get("onset", NOW - HOUR), change.get("ends", at_local(15, 4))
    new = wire(severity=change.get("severity", "Moderate"), onset=onset, ends=ends)
    _, painted, tracker = _tracked((wire(),), (new,))
    assert painted.island.dy == 0.0 and painted.island.below == () and not tracker.animating(1.0)
    assert strings(painted) == [title, sub] and painted.island.content.keyline == accent


def test_an_updated_alert_does_not_slide_over_itself_when_the_others_go() -> None:
    first, painted, _ = _tracked((wire("Flood Warning", "Severe"), wire()), (wire("Flood Warning", "Severe"),))
    assert strings(first)[0] == "Flood Warning 1/2" and strings(painted)[0] == "Flood Warning"
    assert painted.island.dy == 0.0 and [layer.dy for layer in painted.island.layers if layer.alpha] == [0.0]
