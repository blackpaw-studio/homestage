"""The event card's bundled art and fonts load from the package, and nothing about them needs numpy at run time."""

from __future__ import annotations

import subprocess
import sys
from importlib import resources

import pytest

from director.card.event import assets
from director.card.event.fonts import ITALIC, REGULAR, load_serif

MAX_BYTES = 6_000_000  # the image carries these; past this the bake has gone wrong


@pytest.mark.parametrize(("name", "mode"), [
    (assets.COOL, "RGB"), (assets.WARM, "RGB"), (assets.LANTERN, "RGBA"), (assets.GLOW, "RGB"), (assets.EMBER, "L"),
])
def test_art_loads_as_a_package_resource(name: str, mode: str) -> None:
    assert assets.load_art(name).mode == mode


def test_art_stays_small_enough_to_ship() -> None:
    files = resources.files("director.card.event.assets").iterdir()
    assert sum(len(f.read_bytes()) for f in files if f.name.endswith(".png")) <= MAX_BYTES


@pytest.mark.parametrize("face", [REGULAR, ITALIC])
def test_fonts_load(face: str) -> None:
    assert load_serif(face, 40).getlength("Rowan") > 0


def test_font_licence_ships_beside_the_fonts() -> None:
    licence = resources.files("director.card.event.fonts").joinpath("OFL.txt").read_text()
    assert "SIL OPEN FONT LICENSE" in licence.upper()


def test_the_card_never_imports_numpy() -> None:
    code = ("import pkgutil, importlib, sys, director.card.event as e\n"
            "for m in pkgutil.walk_packages(e.__path__, e.__name__ + '.'): importlib.import_module(m.name)\n"
            "sys.exit('numpy' in sys.modules)")
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
