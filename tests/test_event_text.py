"""Words on the event card: any name or song fits its space, and odd characters never leave a box."""

from __future__ import annotations

import pytest

from director.card.event import text
from director.card.event.fonts import load_serif
from director.card.event.text import SONG_TITLE, fit_line, fit_name, plain

WIDTH = 960


@pytest.mark.parametrize("name", ["W" * 24, "i", "J", "Rowan", "Ångström", "Maximiliana Rose-Everhart"])
def test_a_name_fits_across_the_card(name: str) -> None:
    fitted = fit_name(name, WIDTH)
    x0, _, x1, _ = fitted.font.getbbox(fitted.text, anchor="ls")
    assert 0 < x1 - x0 <= WIDTH


def test_a_name_is_cut_only_when_it_cannot_shrink_further() -> None:
    assert fit_name("Maximiliana Rose-Everhart", WIDTH).text == "Maximiliana Rose-Everhart"
    assert fit_name("W" * 24, WIDTH).text.endswith("…")


def test_a_short_name_is_larger_than_a_long_one() -> None:
    assert fit_name("Ida", WIDTH).font.size > fit_name("Bartholomew", WIDTH).font.size


def test_a_tall_accent_takes_no_more_height_than_plain_letters() -> None:
    def height(name: str) -> int:
        fitted = fit_name(name, WIDTH)
        return -fitted.font.getbbox(fitted.text, anchor="ls")[1]
    assert height("Åse") <= height("Alf") * 1.05


def test_a_long_title_shrinks_then_gets_an_ellipsis() -> None:
    short, longer, endless = (fit_line(t, SONG_TITLE, 760) for t in ("Slow", "Slow Carousel in the Rain", "a b" * 70))
    assert short.font.size > longer.font.size and not longer.text.endswith("…")
    assert endless.text.endswith("…")
    assert all(f.font.getlength(f.text) <= 760 for f in (short, longer, endless))


class CountingFont:
    """A real font that counts how often a line is measured."""

    def __init__(self, font, measured: list[str]) -> None:
        self._font, self._measured = font, measured

    def getlength(self, line: str) -> float:
        self._measured.append(line)
        return self._font.getlength(line)

    def __getattr__(self, name: str):
        return getattr(self._font, name)


def test_a_very_long_title_is_cut_as_late_as_possible_in_few_measurements(monkeypatch) -> None:
    title, measured = ("Slow  Carousel in the Rain, " * 20)[:512], []
    monkeypatch.setattr(text, "load_serif", lambda face, px: CountingFont(load_serif(face, px), measured))
    fitted = fit_line(title, SONG_TITLE, 760)
    assert len(measured) <= 20
    length = load_serif(SONG_TITLE.serif, SONG_TITLE.sizes[-1]).getlength
    fits = [n for n in range(1, len(title) + 1) if length(title[:n].rstrip() + "…") <= 760]
    assert fitted.text == title[:max(fits)].rstrip() + "…"


def test_a_space_too_narrow_for_any_letter_gets_the_ellipsis_alone() -> None:
    assert fit_line("Slow", SONG_TITLE, 1).text == "…"


@pytest.mark.parametrize(("raw", "shown"), [
    ("  Paper \n\t Boats ", "Paper Boats"),
    ("Rowan ♥", "Rowan"),
    ("Paper Boats (紙の船)", "Paper Boats"),
    ("🎈", ""),
    ("Zoe\u0308", "Zoë"),
    ("Тихая карусель", "Тихая карусель"),
    ("", ""),
])
def test_only_characters_a_bundled_face_has_are_drawn(raw: str, shown: str) -> None:
    assert plain(raw) == shown


def test_a_script_the_serif_lacks_is_set_in_one_face_that_has_it() -> None:
    serif, other = fit_line("Slow", SONG_TITLE, 760), fit_line("Тихая карусель", SONG_TITLE, 760)
    assert serif.font.getname()[0].startswith("DM Serif")
    assert other.font.getname()[0].startswith("Inter")
