"""The progress card's content: what the end, start, percent and detail fields add up to."""

from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from director.card.progress_state import progress_content
from director.rules import Card, CardField, ProgressRoles
from tests.card_scenes import NOW, FakeHaView, ent

NY = ZoneInfo("America/New_York")
MIN = timedelta(minutes=1)


def stamp(delta: timedelta):
    return ent((NOW + delta).isoformat(), device_class="timestamp")


def card(**roles) -> Card:
    names = ("end", "start", "percent", "cycle", "program")
    return Card(title="Laundry", layout="progress",
                fields=tuple(CardField(label=label, entity_id=f"sensor.w_{key}")
                             for label, key in zip(("Done", "Started", "Progress", "Cycle", "Program"), names)),
                progress=ProgressRoles(**{"end": 0, **roles}))


def ha(**entities) -> FakeHaView:
    return FakeHaView(entities={f"sensor.w_{key}": value for key, value in entities.items()})


def content(c: Card, view: FakeHaView, now=NOW):
    return progress_content(c, view, now, NY)


def test_start_and_end_give_the_fraction_and_both_times():
    got = content(card(start=1), ha(end=stamp(18 * MIN), start=stamp(-32 * MIN)))
    assert got.hero == "Done 7:48 PM"
    assert got.fraction == pytest.approx(32 / 50)
    assert (got.elapsed, got.remaining, got.done) == ("32 min", "−18 min", False)
    assert (got.clock, got.title) == ("7:30", "Laundry")


def test_percent_wins_over_start_and_derives_the_elapsed_time():
    got = content(card(start=1, percent=2), ha(end=stamp(18 * MIN), start=stamp(-5 * MIN), percent=ent("64")))
    assert got.fraction == pytest.approx(0.64)
    assert got.elapsed == "32 min"  # 18 min left is 36 % of the cycle: 18 * 64 / 36


def test_an_unusable_percent_falls_back_to_start():
    got = content(card(start=1, percent=2), ha(end=stamp(18 * MIN), start=stamp(-32 * MIN), percent=ent("unknown")))
    assert got.fraction == pytest.approx(32 / 50)


def test_minutes_only_has_no_fraction_and_no_elapsed_time():
    got = content(card(), ha(end=ent("18", unit_of_measurement="min")))
    assert got.hero == "Done 7:48 PM"
    assert (got.fraction, got.elapsed, got.remaining) == (None, None, "−18 min")


def test_remaining_time_rounds_up_and_long_spans_use_hours():
    assert content(card(), ha(end=stamp(timedelta(seconds=61)))).remaining == "−2 min"
    assert content(card(), ha(end=stamp(65 * MIN))).remaining == "−1 h 5 min"


def test_a_finished_cycle_is_full_and_says_done():
    got = content(card(start=1), ha(end=stamp(-5 * MIN), start=stamp(-55 * MIN)))
    assert (got.done, got.fraction, got.remaining) == (True, 1.0, "Done")
    assert got.hero == "Done 7:25 PM"
    assert got.elapsed == "50 min"  # the whole cycle, not the time since start


def test_the_end_moment_itself_is_done():
    assert content(card(), ha(end=stamp(timedelta(0)))).done is True


@pytest.mark.parametrize("end", [ent("unavailable"), ent("soon"), ent("18", unit_of_measurement="s"),
                                 ent("nan"), ent("-4", unit_of_measurement="min")])
def test_an_end_that_gives_no_moment_gives_no_content(end):
    assert content(card(), ha(end=end)) is None


def test_a_missing_end_entity_gives_no_content():
    assert content(card(), ha()) is None


def test_a_start_at_or_after_the_end_gives_no_fraction():
    got = content(card(start=1), ha(end=stamp(18 * MIN), start=stamp(18 * MIN)))
    assert (got.fraction, got.elapsed) == (None, None)


def test_a_start_still_ahead_clamps_to_an_empty_bar():
    got = content(card(start=1), ha(end=stamp(30 * MIN), start=stamp(5 * MIN)))
    assert (got.fraction, got.elapsed) == (0.0, "0 min")


def test_details_are_formatted_and_hidden_values_dropped():
    got = content(card(details=(3, 4)), ha(end=stamp(18 * MIN), cycle=ent("Rinse"), program=ent("unavailable")))
    assert got.details == ("Rinse",)


def test_details_keep_their_order():
    got = content(card(details=(4, 3)), ha(end=stamp(18 * MIN), cycle=ent("Rinse"), program=ent("Eco")))
    assert got.details == ("Eco", "Rinse")


def test_a_card_without_progress_roles_gives_no_content():
    plain = Card(title="x", fields=(CardField(label="a", entity_id="sensor.w_end"),))
    assert content(plain, ha(end=stamp(MIN))) is None


def test_a_huge_minutes_left_gives_no_content_instead_of_overflowing_the_date():
    assert content(card(), ha(end=ent("4294967295", unit_of_measurement="min"))) is None


def test_a_minutes_left_sensor_resting_at_zero_does_not_invent_a_moving_finish_time():
    resting = ha(end=ent("0", unit_of_measurement="min"))
    first, later = content(card(), resting), content(card(), resting, NOW + 7 * MIN)
    assert (first.done, first.remaining, first.fraction) == (True, "Done", 1.0)
    assert first.hero == later.hero == "Done"  # the label alone: the moment it ended is not known


# ---- the live-video panel's content: never None, every part optional --------------------------

from director.card.progress_state import panel_content  # noqa: E402


def panel(c: Card, view: FakeHaView, now=NOW):
    return panel_content(c, view, now, NY)


def test_the_panel_has_the_progress_cards_hero_remaining_time_and_details():
    got = panel(card(start=1, details=(3, 4)), ha(end=stamp(18 * MIN), start=stamp(-32 * MIN),
                                                    cycle=ent("Rinse"), program=ent("Cottons")))
    assert (got.clock, got.title, got.hero, got.remaining) == ("7:30", "Laundry", "Done 7:48 PM", "−18 min")
    assert got.details == ("Rinse", "Cottons")
    assert got.fraction == pytest.approx(32 / 50) and got.percent == "64%"


def test_the_panels_percent_is_the_percent_field_rounded():
    got = panel(card(percent=2), ha(end=stamp(18 * MIN), percent=ent("37.6")))
    assert (got.percent, got.fraction) == ("38%", pytest.approx(0.376))


def test_a_panel_without_an_end_keeps_the_title_details_and_bar():
    got = panel(card(percent=2, details=(3,)), ha(end=ent("unavailable"), percent=ent("40"), cycle=ent("Rinse")))
    assert (got.hero, got.remaining) == (None, None)
    assert got.fraction == pytest.approx(0.4) and got.percent == "40%" and got.details == ("Rinse",)


def test_a_panel_with_no_home_assistant_is_its_title_alone():
    got = panel(card(start=1, percent=2, details=(3,)), FakeHaView(entities={}, connected=False))
    assert got.title == "Laundry"
    assert (got.hero, got.remaining, got.fraction, got.percent, got.details) == (None, None, None, None, ())


def test_a_finished_panel_is_full_and_done():
    got = panel(card(start=1), ha(end=stamp(-2 * MIN), start=stamp(-50 * MIN)))
    assert (got.fraction, got.percent, got.remaining) == (1.0, "100%", "Done")
