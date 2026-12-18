"""The now_playing activity: when it shows (the probe), then how it draws."""

from __future__ import annotations

from datetime import datetime, timezone
from types import MappingProxyType

import pytest

from director.activities.model import Activity
from director.activities.select import Inactive, Selected, select
from director.ha import EntityData

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
ENTITY = "now_playing.atv_living_room"


def player(state="playing", **attributes) -> EntityData:
    return EntityData(state, MappingProxyType({"title": "Blue in Green", **attributes}))


def activity(when: str | None = None) -> Activity:
    condition = None if when is None else {"type": "ha_state", "entity_id": ENTITY, "match": {"equals": when},
                                           "hold_after_min": 5, "max_min": None}
    return Activity(id="np", name="Now playing", enabled=True, entity=ENTITY, template={"type": "now_playing"},
                    active_when=condition)


class Ha:
    def __init__(self, data: EntityData | None) -> None:
        self.data = data

    def entity(self, entity_id):
        return self.data if entity_id == ENTITY else None


def shown(entity: EntityData | None, a: Activity | None = None) -> bool:
    return isinstance(select((a or activity(),), Ha(entity), NOW), Selected)


@pytest.mark.parametrize("state", ["playing", "paused"])
def test_it_shows_while_the_player_plays_or_is_paused(state):
    assert shown(player(state))


@pytest.mark.parametrize("state", ["stopped", "idle", "disconnected"])
def test_it_is_hidden_when_stopped_idle_or_disconnected(state):
    assert not shown(player(state))


def test_an_unknown_player_is_skipped_with_a_reason():
    got = select((activity(),), Ha(None), NOW)
    assert isinstance(got, Inactive) and "not available" in got.reasons[0].text


@pytest.mark.parametrize("title", [None, "", "   "])
def test_with_nothing_to_name_there_is_nothing_to_draw_whatever_the_condition_says(title):
    assert not shown(player("playing", title=title))
    assert not shown(player("playing", title=title), activity(when="playing"))


def test_a_custom_condition_replaces_the_default():
    assert not shown(player("paused"), activity(when="playing"))  # the condition decides, not the default
    assert shown(player("playing"), activity(when="playing"))


# ---- the template --------------------------------------------------------------------------------------

from datetime import timedelta  # noqa: E402

from PIL import Image  # noqa: E402

from director.activities.logos import NO_LOGOS  # noqa: E402
from director.activities.now_playing_entities import Art  # noqa: E402
from director.card.header.island import Geometry  # noqa: E402
from director.card.header.pair import pick_tier  # noqa: E402
from director.card.header.shapes import R, T, Logo  # noqa: E402
from director.card.header.templates import RENDERERS, TEMPLATES  # noqa: E402
from director.card.header.templates import now_playing as np_template  # noqa: E402
from director.card.header.tokens import FRAME, MARGIN  # noqa: E402
from director.card.np_layout import PAUSED_ALPHA, TRACK_ALPHA, WHITE  # noqa: E402
from tests.island_padding import content_insets  # noqa: E402
from tests.test_header_island import TZ, Ha as IslandHa, header  # noqa: E402

TILE = Image.new("RGBA", (128, 128), (200, 30, 30, 255))
MUSIC = {"title": "Blue in Green", "artist": "Miles Davis", "position": 30.0, "duration": 337.0, "updated_at": NOW,
         "artwork": Art("a1", TILE), "artwork_hash": "a1", "icon": None, "app_id": "com.apple.TVMusic"}


def media(state="playing", **over) -> EntityData:
    return EntityData(state, MappingProxyType({**MUSIC, **over}))


def island(entity: EntityData, clock: bool = True, now: datetime = NOW):
    ha = IslandHa(**{ENTITY.replace(".", "__"): entity})
    return header(activity(), ha=ha, clock=clock).pose(now, None).island


def prims(entity: EntityData, **kw):
    return island(entity, **kw).content.prims


def bars(entity: EntityData, **kw) -> list[R]:
    return [p for p in prims(entity, **kw) if isinstance(p, R) and p.h <= np_template.BAR_H]


def test_the_template_is_registered_for_the_header():
    assert "now_playing" in TEMPLATES and "now_playing" in RENDERERS


def test_the_island_shows_the_artwork_the_title_and_the_artist():
    got = prims(media())
    assert [p.key for p in got if isinstance(p, Logo)] == ["a1"]
    assert [p.s for p in got if isinstance(p, T)] == ["Blue in Green", "Miles Davis"]


def test_a_tv_episode_shows_its_series_and_season_and_episode_when_there_is_no_artist():
    tv = media(artist=None, title="Pilot", series="Severance", season=2, episode=5)
    assert [p.s for p in prims(tv) if isinstance(p, T)] == ["Pilot", "Severance · S2·E5"]
    assert [p.s for p in prims(media(artist=None, series=None, season=2, episode=5)) if isinstance(p, T)][1:] == [
        "S2·E5"]


def test_with_no_artist_or_series_the_second_line_is_left_out():
    assert [p.s for p in prims(media(artist=None)) if isinstance(p, T)] == ["Blue in Green"]


def test_the_progress_bar_is_drawn_only_when_the_length_is_known():
    assert len(bars(media())) == 2  # the track and the fill
    assert bars(media(duration=None)) == []
    assert bars(media(duration=0.0)) == []


def test_the_bar_fills_in_proportion_to_where_the_item_is():
    half = bars(media(position=50.0, duration=100.0))
    assert half[1].w == pytest.approx(half[0].w / 2, abs=1)
    assert len(bars(media(position=0.0))) == 1  # nothing played: the track alone


def test_a_playing_item_moves_on_with_the_clock_and_never_past_its_length():
    later = NOW + timedelta(seconds=100)
    assert np_template.live_position(media().attributes, "playing", later) == pytest.approx(130.0)
    assert np_template.live_position(media().attributes, "playing", NOW + timedelta(hours=9)) == 337.0


def test_a_paused_item_holds_still_and_its_bar_dims():
    later = NOW + timedelta(seconds=100)
    assert np_template.live_position(media("paused").attributes, "paused", later) == 30.0
    playing, paused = bars(media()), bars(media("paused"))
    assert playing[0].alpha == paused[0].alpha == TRACK_ALPHA
    assert paused[1].alpha == PAUSED_ALPHA and playing[1].alpha == 1.0 and playing[1].color != paused[1].color


def test_the_progress_step_changes_only_when_the_bar_would():
    attrs = media(position=0.0, duration=3600.0).attributes
    assert np_template.progress_step(attrs, "playing", NOW) == 0
    # An hour split into BAR_STEPS: a step is a few seconds, so one second is not a new step but a minute is.
    assert np_template.progress_step(attrs, "playing", NOW + timedelta(seconds=1)) == 0
    assert np_template.progress_step(attrs, "playing", NOW + timedelta(seconds=60)) > 0
    assert np_template.progress_step(media(duration=None).attributes, "playing", NOW) is None


def test_the_next_step_is_due_while_playing_and_never_while_paused_or_without_a_length():
    attrs = media(position=0.0, duration=3600.0).attributes
    due = np_template.next_step_in(attrs, "playing", NOW)
    assert 0 < due <= 3600 / np_template.BAR_STEPS + 0.01
    assert np_template.next_step_in(attrs, "paused", NOW) is None
    assert np_template.next_step_in(media(duration=None).attributes, "playing", NOW) is None
    assert np_template.next_step_in(media(position=337.0).attributes, "playing", NOW) is None  # already at the end


def test_with_no_artwork_the_apps_icon_stands_in_and_with_neither_a_plain_tile_does():
    icon = Art("com.apple.TVMusic#1", TILE)
    assert [p.key for p in prims(media(artwork=None, icon=icon)) if isinstance(p, Logo)] == ["com.apple.TVMusic#1"]
    plain = prims(media(artwork=None, icon=None))
    assert not [p for p in plain if isinstance(p, Logo)]
    assert [p for p in plain if isinstance(p, R) and p.w == p.h == np_template.ART]


@pytest.mark.parametrize("clock", [True, False])
@pytest.mark.parametrize("extra", [{}, {"duration": None}, {"artist": None, "duration": None},
                                   {"title": "A very long title " * 8, "artist": "An equally long artist " * 6}])
def test_the_islands_ink_keeps_its_padding_with_the_clock_on_and_off(clock, extra):
    pose = island(media(**extra), clock=clock)
    got = content_insets(pose.geometry, pose.content)
    assert got.ok(), got


def test_a_long_title_and_artist_are_ellipsized():
    got = [p.s for p in prims(media(title="A very long title " * 8, artist="An equally long artist " * 6))
           if isinstance(p, T)]
    assert all(s.endswith("…") for s in got)


def test_the_pair_form_is_the_title_over_the_second_line():
    form = np_template.pair(activity(), media(), NOW, TZ, NO_LOGOS)
    drawn = form.draw(Geometry(300, 900)).prims
    assert [p.s for p in drawn if isinstance(p, T)] == ["Blue in Green", "Miles Davis"]
    assert not [p for p in drawn if isinstance(p, Logo)]


def test_the_compact_is_the_artwork_and_a_title_that_gives_way_to_the_artwork_alone():
    tiers = np_template.compact(activity(), media(title="A rather long song title indeed"), NOW, TZ, NO_LOGOS)
    assert [t.has_value for t in tiers] == [True, True, False]
    assert [t.w for t in tiers] == sorted((t.w for t in tiers), reverse=True)
    full, short, glyph = (t.draw(Geometry(700, 700 + t.w)).prims for t in tiers)
    assert all(any(isinstance(p, Logo) and p.key == "a1" for p in prims_) for prims_ in (full, short, glyph))
    assert [p.s for p in full if isinstance(p, T)][0].startswith("A rather")
    assert [p.s for p in short if isinstance(p, T)][0].endswith("…")
    assert not [p for p in glyph if isinstance(p, T)]


def test_the_compact_fits_the_row_it_is_given_by_dropping_the_title():
    primary = np_template.pair(activity(), media(), NOW, TZ, NO_LOGOS)
    tiers = np_template.compact(activity(), media(), NOW, TZ, NO_LOGOS)
    tight = primary.need + 24 + tiers[-1].w
    assert pick_tier(tight, primary, tiers) is tiers[-1]


def compact_bars(entity: EntityData, tier: int = 0) -> list[R]:
    tiers = np_template.compact(activity(), entity, NOW, TZ, NO_LOGOS)
    return [p for p in tiers[tier].draw(Geometry(700, 700 + tiers[tier].w)).prims if isinstance(p, R)
            and p.h < np_template.BAR_H + 1]


def test_the_compact_carries_the_progress_bar_under_its_title_while_the_length_is_known():
    tiers = np_template.compact(activity(), media(), NOW, TZ, NO_LOGOS)
    geo = Geometry(700, 700 + tiers[0].w)
    drawn = tiers[0].draw(geo).prims
    title = next(p for p in drawn if isinstance(p, T))
    track, fill = compact_bars(media())
    assert track.y > title.base and track.y + track.h < geo.cy + 74  # under the title, inside the capsule
    assert track.alpha == TRACK_ALPHA and 0 < fill.w < track.w
    assert fill.w / track.w == pytest.approx(30 / 337, abs=0.01)  # a named tolerance: the fill is quantised
    assert compact_bars(media(duration=None)) == []
    assert compact_bars(media(state="paused"), 0)[1].alpha == PAUSED_ALPHA


def test_the_artwork_only_compact_has_no_bar():
    assert not [p for p in np_template.compact(activity(), media(), NOW, TZ, NO_LOGOS)[-1].draw(
        Geometry(700, 800)).prims if isinstance(p, R)]


# ---- the tint ------------------------------------------------------------------------------------------

TINT = (40, 160, 220)
TINT_HEX = "#28a0dc"
GOLD_HEX = np_template.GOLD
SOFT_WASH_MAX = 0.3  # a wash at or past this reads as a colored panel, not a tint


def washes(entity: EntityData, **kw):
    return island(entity, **kw).content.washes


def test_with_a_tint_the_full_island_uses_it_for_keyline_bar_and_a_soft_wash_at_the_artwork_end():
    pose = island(media(tint=TINT))
    assert pose.content.keyline == TINT_HEX
    assert bars(media(tint=TINT))[1].color == TINT_HEX
    (wash,) = pose.content.washes
    assert wash.color == TINT_HEX and wash.end == "left"
    assert 0 < wash.strength < SOFT_WASH_MAX  # visible, yet soft enough not to compete with the title


def test_with_a_tint_the_pair_and_compact_forms_take_the_keyline_only():
    attrs = media(tint=TINT).attributes
    form = np_template.pair(activity(), media(tint=TINT), NOW, TZ, NO_LOGOS)
    assert form.draw(Geometry(300, 900)).keyline == TINT_HEX
    tiers = np_template.compact(activity(), media(tint=TINT), NOW, TZ, NO_LOGOS)
    for tier in tiers:
        drawn = tier.draw(Geometry(300, 900))
        assert drawn.keyline == TINT_HEX and not drawn.washes
    fills = [p for p in tiers[0].draw(Geometry(300, 900)).prims if isinstance(p, R) and p.h <= np_template.C_BAR_H]
    assert fills[1].color == TINT_HEX
    assert attrs["tint"] == TINT


def test_paused_keeps_the_keyline_and_wash_tinted_and_the_bar_white():
    pose = island(media("paused", tint=TINT))
    assert pose.content.keyline == TINT_HEX and pose.content.washes[0].color == TINT_HEX
    fill = bars(media("paused", tint=TINT))[1]
    assert (fill.color, fill.alpha) == (WHITE, PAUSED_ALPHA)
    paused_tiers = np_template.compact(activity(), media("paused", tint=TINT), NOW, TZ, NO_LOGOS)
    fills = [p for p in paused_tiers[0].draw(Geometry(300, 900)).prims if isinstance(p, R) and p.h <= np_template.C_BAR_H]
    assert (fills[1].color, fills[1].alpha) == (WHITE, PAUSED_ALPHA)


@pytest.mark.parametrize("extra", [{}, {"tint": None}])
def test_with_no_tint_it_is_gold_with_no_wash_as_before(extra):
    pose = island(media(**extra))
    assert pose.content.keyline == GOLD_HEX and pose.content.washes == ()
    assert bars(media(**extra))[1].color == GOLD_HEX
    assert np_template.pair(activity(), media(**extra), NOW, TZ, NO_LOGOS).draw(Geometry(300, 900)).keyline == GOLD_HEX
