"""The New Year scene: what a frame shows at each moment, and that it is the same every time it is drawn."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageStat

from director.card.event.new_year import scene as scene_module
from director.card.event.new_year.fireworks import LONGEST_S, MAKES, bake, shells_at
from director.card.event.new_year.lettering import clock_words, count_text, gilt
from director.card.event.new_year.scene import STILL_T, Scene

FIXTURES = Path(__file__).parent / "fixtures" / "cards"
SIDE = 1088
# the four looks: the moment drawn and the moment after which nothing more is fired
LOOKS = {"countdown": (-276.5, float("inf")), "last-ten": (-6.45, float("inf")), "celebration": (4.27, float("inf")),
         "calm": (60.0, 40.0)}


@pytest.fixture(scope="module")
def scene() -> Scene:
    return Scene(2027)


@pytest.mark.parametrize(("t", "text"), [
    (-86_399.0, "23:59:59"), (-3600.0, "1:00:00"), (-3599.0, "59:59"), (-277.0, "4:37"), (-11.0, "0:11"),
    (-10.0, "10"), (-9.5, "10"), (-9.0, "9"), (-0.05, "1"),
])
def test_the_count_reads_as_a_clock_then_as_single_numbers(t: float, text: str) -> None:
    assert count_text(t) == text


@pytest.mark.parametrize("text", ["4:37", "10:00", "1:00:00", "23:59:59", "8759:59:59"])
def test_every_length_of_countdown_fits_the_card(text: str) -> None:
    words = clock_words(text, gilt)
    left, _, right, _ = words.mask.getbbox()
    assert words.xy[0] + left >= 0 and words.xy[0] + right <= SIDE


def test_a_kind_of_shell_is_drawn_the_same_every_time() -> None:
    def pixels() -> list[bytes]:
        return [cel.heat.tobytes() + cel.small.tobytes() for cel in bake(MAKES["small"])]

    assert pixels() == pixels()


def test_two_scenes_draw_the_same_picture(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    # drawing the shells takes seconds and is checked above, so the second scene borrows the first's
    monkeypatch.setattr(scene_module, "bake",
                        lambda make: scene._cels[next(name for name, m in MAKES.items() if m == make)])
    other = Scene(2027)
    for t, until in LOOKS.values():
        assert other.frame(t, until).tobytes() == scene.frame(t, until).tobytes(), t


def test_a_frame_does_not_depend_on_what_was_drawn_before(scene: Scene) -> None:
    first = scene.frame(-6.45).tobytes()
    scene.frame(30.0)
    scene.frame(-500.0)
    assert scene.frame(-6.45).tobytes() == first


def test_each_of_the_last_ten_seconds_looks_different(scene: Scene) -> None:
    assert len({scene.frame(-n + 0.5).tobytes() for n in range(1, 11)}) == 10


def test_after_the_last_shell_burns_out_nothing_is_left_in_the_air() -> None:
    until = 40.0
    assert shells_at(until - 1, until)
    assert all(shells_at(until + LONGEST_S + 1 + i / 2, until) == () for i in range(60))
    assert shells_at(until + LONGEST_S + 1, float("inf"))


def test_no_shell_is_fired_after_the_show_is_told_to_stop() -> None:
    until = 40.0
    for i in range(200):
        t = until - 5 + i / 15
        assert all(s.breaks - 0.85 <= until for s in shells_at(t, until))


@pytest.mark.parametrize("t", [-31_000_000.0, -86_400.0, -0.0, 0.0, 3600.0, 1_000_000.0])
def test_any_moment_can_be_drawn(scene: Scene, t: float) -> None:
    assert scene.frame(t).size == (SIDE, SIDE)


def test_the_still_is_the_sky_at_its_fullest(scene: Scene) -> None:
    assert scene.still().tobytes() == scene.frame(STILL_T).tobytes()


@pytest.mark.parametrize("name", LOOKS)
def test_each_look_matches_its_baseline(scene: Scene, name: str) -> None:
    drawn = scene.frame(*LOOKS[name]).resize((272, 272), Image.Resampling.BOX)
    expected = Image.open(FIXTURES / f"new-year-{name}.png").convert("RGB")
    # another platform may round a blur or a sine differently, never by more than a shade here and there
    assert max(ImageStat.Stat(ImageChops.difference(drawn, expected)).mean) < 1.0
