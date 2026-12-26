"""Which song an event card shows: the pause rule, late artwork and players that go away."""

from __future__ import annotations

from PIL import Image

from director.card.event.song import ART_WAIT_S, PAUSE_HOLD_S, QUIET_HOLD_S, SongGate, advance, playing_song
from director.now_playing_state import NpState

ART = Image.new("RGB", (4, 4), "teal")
OTHER_ART = Image.new("RGB", (4, 4), "coral")


def state(play_state: str, title: str | None = "Slow Carousel", art: str | None = "a1",
          status: str = "connected") -> NpState:
    return NpState(status=status, play_state=play_state, title=title, artist="Odd Meridian", artwork_hash=art)


def play(*steps: tuple[float, NpState | None, Image.Image | None], gate: SongGate = SongGate()) -> SongGate:
    for mono, now, art in steps:
        gate = advance(gate, now, art, mono)
    return gate


def title(gate: SongGate) -> str | None:
    return None if gate.shown is None else gate.shown.title


PLAYING = play((0, state("playing"), ART))


def test_a_playing_song_shows_with_its_artwork() -> None:
    assert (title(PLAYING), PLAYING.shown.artist, PLAYING.shown.art_key) == ("Slow Carousel", "Odd Meridian", "a1")
    assert PLAYING.shown.art is ART


def test_a_song_already_paused_never_shows() -> None:
    gate = SongGate()
    for mono in range(0, 200, 5):
        gate = advance(gate, state("paused"), ART, mono)
        assert gate.shown is None


def test_a_paused_song_stays_a_minute_then_goes() -> None:
    paused = play((10, state("paused"), ART), gate=PLAYING)
    assert title(play((10 + PAUSE_HOLD_S - 1, state("paused"), ART), gate=paused)) == "Slow Carousel"
    gone = play((10 + PAUSE_HOLD_S + 1, state("paused"), ART), gate=paused)
    assert gone.shown is None
    assert play((500, state("paused"), ART), gate=gone).shown is None


def test_a_short_gap_between_tracks_never_hides_the_song() -> None:
    for gap in ("paused", "idle", "stopped"):
        gate = PLAYING
        for tenth in range(100, 130):
            gate = play((tenth / 10, state(gap, title=None, art=None), None), gate=gate)
            assert title(gate) == "Slow Carousel"
        gate = play((13, state("playing", "Paper Boats", "a2"), OTHER_ART), gate=gate)
        assert title(gate) == "Paper Boats"


def test_resuming_starts_the_minute_again() -> None:
    gate = play((10, state("paused"), ART), (60, state("playing"), ART), (65, state("paused"), ART), gate=PLAYING)
    assert title(play((65 + PAUSE_HOLD_S - 1, state("paused"), ART), gate=gate)) == "Slow Carousel"
    assert play((65 + PAUSE_HOLD_S + 1, state("paused"), ART), gate=gate).shown is None


def test_skipping_while_paused_keeps_the_song_that_was_playing() -> None:
    gate = play((10, state("paused"), ART), (12, state("paused", "Paper Boats", "a2"), OTHER_ART), gate=PLAYING)
    assert title(gate) == "Slow Carousel"
    assert title(play((14, state("playing", "Paper Boats", "a2"), OTHER_ART), gate=gate)) == "Paper Boats"


def test_a_player_that_stops_or_goes_away_is_hidden_soon_but_not_at_once() -> None:
    for gone in (None, state("idle"), state("stopped"), state("playing", status="connecting"),
                 state("playing", title=None), state("playing", title="  ")):
        gate = play((10, gone, None), gate=PLAYING)
        assert title(play((10 + QUIET_HOLD_S - .5, gone, None), gate=gate)) == "Slow Carousel"
        assert play((10 + QUIET_HOLD_S + .5, gone, None), gate=gate).shown is None


def test_a_paused_player_that_then_stops_is_hidden_soon() -> None:
    gate = play((10, state("paused"), ART), (20, state("idle"), None), gate=PLAYING)
    assert play((20 + QUIET_HOLD_S + .5, state("idle"), None), gate=gate).shown is None


def test_loading_the_next_track_keeps_the_song() -> None:
    gate = play(*((10 + i, state("loading", title=None, art=None), None) for i in range(30)), gate=PLAYING)
    assert title(gate) == "Slow Carousel"
    assert title(play((50, state("loading", "Paper Boats", "a2"), OTHER_ART), gate=gate)) == "Paper Boats"


def test_a_new_song_waits_a_moment_for_its_artwork() -> None:
    new = state("playing", "Paper Boats", "a2")
    gate = play((10, new, None), gate=PLAYING)
    assert title(gate) == "Slow Carousel"
    assert title(play((11, new, OTHER_ART), gate=gate)) == "Paper Boats"
    late = play((10 + ART_WAIT_S + .1, new, None), gate=gate)
    assert (title(late), late.shown.art_key) == ("Paper Boats", None)
    assert play((20, new, OTHER_ART), gate=late).shown.art is OTHER_ART


def test_pausing_just_after_a_skip_keeps_the_new_song_for_the_minute() -> None:
    paused = state("paused", "Paper Boats", "a2")
    gate = play((10, state("playing", "Paper Boats", "a2"), None), (11, paused, None), gate=PLAYING)
    assert title(gate) == "Paper Boats"
    assert title(play((11 + PAUSE_HOLD_S - 1, paused, None), gate=gate)) == "Paper Boats"
    assert play((11 + PAUSE_HOLD_S + 1, paused, None), gate=gate).shown is None


def test_artwork_that_arrives_during_a_pause_joins_the_song_without_restarting_the_minute() -> None:
    paused = state("paused", "Paper Boats", "a2")
    gate = play((10, state("playing", "Paper Boats", "a2"), None), (11, paused, None), (14, paused, OTHER_ART),
                gate=PLAYING)
    assert gate.shown.art is OTHER_ART and gate.shown.art_key == "a2"
    assert play((11 + PAUSE_HOLD_S + 1, paused, OTHER_ART), gate=gate).shown is None


def test_skipping_again_during_that_pause_is_still_ignored() -> None:
    gate = play((10, state("playing", "Paper Boats", "a2"), None), (11, state("paused", "Half Past Summer", "a3"), ART),
                (12, state("paused", "Half Past Summer", "a3"), ART), gate=PLAYING)
    assert (title(gate), gate.shown.art) == ("Paper Boats", None)


def test_songs_skipped_past_while_waiting_are_never_shown() -> None:
    gate = PLAYING
    for i in range(5):
        gate = play((10 + i, state("playing", f"Skipped {i}", f"b{i}"), None), gate=gate)
        assert title(gate) == "Slow Carousel"


def test_artwork_that_drops_out_does_not_take_the_picture_away() -> None:
    gate = play(*((10 + i, state("playing", art=None), None) for i in range(10)), gate=PLAYING)
    assert gate.shown is PLAYING.shown


def test_a_still_shows_only_a_song_that_is_playing() -> None:
    assert playing_song(state("playing"), ART).title == "Slow Carousel"
    assert playing_song(state("paused"), ART) is None
    assert playing_song(None, None) is None
