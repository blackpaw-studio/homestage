"""The bundled Inter Display faces load from the package and rasterize with the basic layout."""

from importlib import resources

import pytest
from PIL import ImageFont

from director.card.fonts import FONT_FILES, load_font


@pytest.mark.parametrize("weight", sorted(FONT_FILES))
def test_bundled_font_renders_digits(weight: int) -> None:
    font = load_font(weight, 64)
    left, top, right, bottom = font.getbbox("123")
    assert right > left and bottom > top
    assert font.layout_engine == ImageFont.Layout.BASIC


def test_licence_ships_with_the_fonts() -> None:
    licence = resources.files("director.card.fonts").joinpath("OFL.txt").read_text()
    assert "SIL OPEN FONT LICENSE" in licence.upper()
