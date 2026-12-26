"""The drawn event card: words stay inside the frame, and a frame depends on nothing but its moment and its song."""

from __future__ import annotations

import pytest
from PIL import Image, ImageChops

from director.card.event.choreography import SONG_FADE_S
from director.card.event.geometry import HORIZON, SIDE
from director.card.event.layer import Layer
from director.card.event.lettering import Lettering
from director.card.event.messages import SONG_RISE, message_layers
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


# ---- the fine print ------------------------------------------------------------------------------

SOLID = 150


def solid(layer: Layer) -> tuple[int, int, int, int]:
    """Where `layer` is solid on the card: its words and artwork, without the soft shade around them."""
    x0, y0, x1, y1 = layer.mask.point(lambda v: 255 * (v > SOLID)).getbbox()
    return layer.xy[0] + x0, layer.xy[1] + y0, layer.xy[0] + x1, layer.xy[1] + y1


@pytest.mark.parametrize("message", ["i", "Åsa’s “2nd” cake serves 4.5 fjords, Ǻ to ç.", "W" * 100, "gj pq " * 16])
def test_any_message_fits_between_the_song_and_the_edge(message: str) -> None:
    song = solid(SongLayer.build(Song("Typography Quay", "Gypsy Jug", ART)).layer)
    x0, y0, x1, y1 = solid(message_layers((message,))[0])
    assert x0 >= MARGIN and x1 <= SIDE - MARGIN and y1 <= SIDE - MARGIN
    assert y0 - (song[3] - SONG_RISE) >= MARGIN


def test_a_message_that_cannot_be_drawn_takes_no_turn() -> None:
    assert len(message_layers(("🎈", "Cake."))) == 1


def test_messages_touch_only_the_bottom_of_the_card(scene: Scene) -> None:
    printed = Scene(EventSpec("Rowan", 7, messages=("Cake at three.", "Games at four."))).frame(LATER)
    changed = ImageChops.difference(printed, scene.frame(LATER)).getbbox()
    assert changed is not None and changed[1] > solid(SongLayer.build(Song("Paper Boats", "Odd Meridian", ART)).layer)[
        3] - SONG_RISE


def test_a_song_sits_higher_all_the_while_the_card_has_messages(scene: Scene) -> None:
    """Also before the first message, and while one song gives way to another."""
    printed = Scene(EventSpec("Rowan", 7, messages=("Cake.",)))
    old, new = (SongLayer.build(Song(title, None, ART)) for title in ("Paper Boats", "Slow Carousel"))
    above = (0, 0, SIDE, message_layers(("Cake.",))[0].xy[1])
    for t, view in ((3.5, SongView(None, old, 2.0)), (LATER, SongView(old, new, LATER - .3)),
                    (LATER, SongView(old, new, LATER - 1.0)), (LATER, SongView(None, new, 0.0))):
        raised = scene.frame(t)
        view.draw(raised, t, SONG_RISE)
        assert printed.frame(t, view).crop(above).tobytes() == raised.crop(above).tobytes()
