"""The still of an event card, for previews."""

from __future__ import annotations

from PIL import Image

from director.card.event.model import EventSpec, Song
from director.card.event.still import current_song, render_still
from director.now_playing_state import NpState

ART = Image.new("RGB", (8, 8), "teal")


class FakeLive:
    def __init__(self, play_state: str) -> None:
        self._state = NpState(status="connected", play_state=play_state, title="Slow Carousel", artwork_hash="a1")

    def state(self, device_id: str) -> NpState | None:
        return self._state if device_id == "den" else None

    def artwork(self, device_id: str) -> Image.Image | None:
        return ART


def test_a_still_shows_the_number_and_the_song() -> None:
    spec, song = EventSpec("Rowan", 7), Song("Slow Carousel", "Odd Meridian", ART)
    full = render_still(spec, song, 360).image
    assert (full.mode, full.size) == ("RGB", (360, 360))
    assert full.tobytes() != render_still(spec, None, 360).image.tobytes()
    assert full.tobytes() != render_still(EventSpec("Rowan"), song, 360).image.tobytes()


def test_only_a_song_that_is_playing_is_current() -> None:
    assert current_song(FakeLive("playing"), "den") == Song("Slow Carousel", None, None, "a1")
    assert current_song(FakeLive("paused"), "den") is None
    assert current_song(FakeLive("playing"), "attic") is None
    assert current_song(FakeLive("playing"), None) is None
    assert current_song(None, "den") is None


def test_a_still_shows_the_first_message() -> None:
    def still(*messages: str) -> bytes:
        return render_still(EventSpec("Rowan", 7, messages=messages), None, 1088).image.tobytes()
    assert still("Cake.", "Games.") == still("Cake.") != still("Games.")
