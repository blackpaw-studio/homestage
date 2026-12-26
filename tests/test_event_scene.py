"""The drawn event card: words stay inside the frame, and a frame depends on nothing but its moment and its song."""

from __future__ import annotations

import pytest
from PIL import Image, ImageChops

from director.card.event.choreography import SONG_FADE_S
from director.card.event.geometry import HORIZON, SIDE
from director.card.event.lettering import Lettering
from director.card.event.model import EventSpec, Song
from director.card.event.scene import Scene
from director.card.event.song_layer import SongLayer, SongView

LATER = 60.0  # past the entrance
ART = Image.new("RGB", (90, 60), (200, 40, 40))
MARGIN = 20  # px between any word and the frame's edge


@pytest.fixture(scope="module")
def scene() -> Scene:
    return Scene(EventSpec("Rowan", 7))


def ink(name: str) -> tuple[int, int, int, int]:
    """The box of everything the greeting and name draw, over black and over white."""
    boxes = []
    for ground in ("black", "white"):
        blank = Image.new("RGB", (SIDE, SIDE), ground)
        drawn = blank.copy()
        Lettering(name).draw(drawn, LATER, LATER, 0.0)
        # past the soft shade behind the words
        boxes.append(ImageChops.difference(blank, drawn).convert("L").point(lambda v: 255 * (v > 170)).getbbox())
    return min(b[0] for b in boxes if b), min(b[1] for b in boxes if b), max(b[2] for b in boxes if b), max(
        b[3] for b in boxes if b)


@pytest.mark.parametrize("name", ["W" * 24, "J", "Ågot", "Fjodor-Kjell Quigley"])
def test_any_name_stays_inside_the_card_and_above_the_song(name: str) -> None:
    x0, y0, x1, y1 = ink(name)
    assert x0 >= MARGIN and x1 <= SIDE - MARGIN
    assert y0 > 430 and y1 < 850  # below the number, above the song


def test_a_name_no_face_can_draw_leaves_the_greeting() -> None:
    assert ink("さくら")


@pytest.mark.parametrize("art", [None, ART])
@pytest.mark.parametrize("title", ["i", "Paper Boats", "W" * 200, "Slow Carousel " * 14])
def test_any_song_stays_inside_the_card(title: str, art: Image.Image | None) -> None:
    layer = SongLayer.build(Song(title, "Odd Meridian and the Quite Long Orchestra of Somewhere", art)).layer
    solid = layer.mask.point(lambda v: 255 * (v > 200)).getbbox()
    assert layer.xy[0] + solid[0] >= MARGIN and layer.xy[0] + solid[2] <= SIDE - MARGIN
    assert layer.xy[1] + solid[1] > HORIZON and layer.xy[1] + solid[3] <= SIDE - MARGIN


def test_a_song_with_no_drawable_title_is_no_song() -> None:
    assert SongLayer.build(Song("🎈")) is None


def test_a_song_that_has_gone_leaves_no_trace(scene: Scene) -> None:
    song = SongLayer.build(Song("Paper Boats", "Odd Meridian", ART))
    never = scene.frame(LATER)
    assert scene.frame(LATER, SongView(None, song, LATER - 9)).tobytes() != never.tobytes()
    assert scene.frame(LATER, SongView(song, None, LATER - SONG_FADE_S)).tobytes() == never.tobytes()


def test_a_frame_is_the_same_whatever_was_drawn_before_it(scene: Scene) -> None:
    fresh = Scene(EventSpec("Rowan", 7))
    for t in (55.0, 55.0 + 1 / 15, 58.0):  # lanterns on their way: the sky's light is newest here
        scene.frame(t - 1 / 15)
        assert scene.frame(t).tobytes() == fresh.frame(t).tobytes()


@pytest.mark.parametrize("size", [1088, 540])
def test_a_frame_has_the_size_asked_for(size: int) -> None:
    image = Scene(EventSpec("Rowan"), size).frame(LATER)
    assert (image.mode, image.size) == ("RGB", (size, size))
