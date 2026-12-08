"""Map tile settings: the template rules, the write-only key, and whether a map can be drawn."""

import pytest

from director.map_tiles import (
    DEFAULT_ATTRIBUTION,
    DEFAULT_URL_TEMPLATE,
    MapTiles,
    check_template,
    resolve_key,
    tile_url,
)


def test_the_default_is_carto_dark_matter_in_its_keyed_form():
    assert DEFAULT_URL_TEMPLATE == "https://basemaps.cartocdn.com/rastertiles/dark_all/{z}/{x}/{y}.png?key={key}"
    assert DEFAULT_ATTRIBUTION == "© OpenStreetMap contributors © CARTO"
    assert check_template(DEFAULT_URL_TEMPLATE) is None


@pytest.mark.parametrize(
    "template",
    [
        "https://tiles.example/{x}/{y}.png",
        "ftp://tiles.example/{z}/{x}/{y}.png",
        "https://tiles.example/" + "a" * 2048 + "/{z}/{x}/{y}.png",
        "https://tiles.example/{z}/{x}/{y}.png {q}",
        "https://tiles.example/{z}/{x}/{y}/{token}.png",
        "https://{z}/{x}/{y}",
        "https:///{z}/{x}/{y}.png",
    ],
)
def test_bad_templates_are_rejected(template):
    assert check_template(template) is not None


@pytest.mark.parametrize(
    "template",
    ["https://{s}.tiles.example/{z}/{x}/{y}{r}.png", "http://192.168.1.9/{z}/{x}/{y}.png?key={key}"],
)
def test_good_templates_pass(template):
    assert check_template(template) is None


def test_the_key_never_shows_in_repr():
    tiles = MapTiles(url_template=DEFAULT_URL_TEMPLATE, attribution="a", api_key="SECRETKEY")
    assert "SECRETKEY" not in repr(tiles) and "SECRETKEY" not in str(tiles)


def test_a_stored_key_wins_over_the_env_fallback():
    tiles = MapTiles(DEFAULT_URL_TEMPLATE, "a", api_key="stored")
    assert resolve_key(tiles, "TILE_KEY", {"TILE_KEY": "from-env"}) == "stored"


def test_the_env_key_applies_only_without_a_stored_key():
    tiles = MapTiles(DEFAULT_URL_TEMPLATE, "a", api_key=None)
    assert resolve_key(tiles, "TILE_KEY", {"TILE_KEY": "from-env"}) == "from-env"
    assert resolve_key(tiles, "TILE_KEY", {}) is None
    assert resolve_key(tiles, None, {"TILE_KEY": "from-env"}) is None
    assert resolve_key(tiles, "TILE_KEY", {"TILE_KEY": ""}) is None


def test_a_keyed_template_without_a_key_has_no_map():
    assert not MapTiles(DEFAULT_URL_TEMPLATE, "a").usable(None)
    assert MapTiles(DEFAULT_URL_TEMPLATE, "a").usable("k")
    assert MapTiles("https://t.example/{z}/{x}/{y}.png", "a").usable(None)


def test_tile_url_substitutes_and_encodes_the_key_and_rotates_subdomains():
    tiles = MapTiles("https://{s}.t.example/{z}/{x}/{y}{r}.png?key={key}", "a")
    assert tile_url(tiles.url_template, 3, 4, 4, "a/b") == "https://a.t.example/3/4/4.png?key=a%2Fb"
    assert tile_url(tiles.url_template, 3, 5, 4, "k").startswith("https://b.")
