"""The still of a New Year card, and that a preview never draws the shells a running show has already drawn."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from PIL import Image

from director.__main__ import build_card_kit
from director.card.event import still as still_module
from director.card.event.model import EventSpec
from director.card.event.still import build_new_year, render_still
from director.card.render import RenderResult
from director.card.render_pool import inline_pool
from director.config import SizeConfig
from director.settings import parse_patch, validate
from director.settings_store import SettingsStore
from tests.fakes import FakeClock
from tests.test_ha_now_playing import StubHa
from tests.test_new_year_feed import new_year_source
from tests.test_settings import make_cfg, raw

SPEC = EventSpec(name="", kind="new_year")
SIZE = 272


class Stub:
    """A scene whose still says which year it is for."""

    def __init__(self, year: int, size: int) -> None:
        self.year, self.size = year, size

    def still(self) -> Image.Image:
        return Image.new("RGB", (self.size, self.size), (self.year % 256, 0, 0))


@pytest.fixture
def made(monkeypatch) -> list[int]:
    """The years of every scene made, starting from an empty store of stills."""
    years: list[int] = []

    def scene(year: int, size: int) -> Stub:
        years.append(year)
        return Stub(year, size)

    monkeypatch.setattr(still_module, "NewYearScene", scene)
    monkeypatch.setattr(still_module, "_STILLS", {})
    return years


def test_a_still_is_drawn_once_for_its_year_and_size(made: list[int]) -> None:
    first = render_still(SPEC, None, SIZE, 2027).image
    assert render_still(SPEC, None, SIZE, 2027).image.tobytes() == first.tobytes()
    assert render_still(SPEC, None, SIZE, 2028).image.tobytes() != first.tobytes()
    assert made == [2027, 2028]


def test_a_preview_during_a_show_draws_no_shells(made: list[int]) -> None:
    scene = build_new_year(2027, SIZE)
    assert render_still(SPEC, None, SIZE, 2027).image.tobytes() == scene.still().tobytes()
    assert made == [2027]


def test_the_stills_kept_are_bounded(made: list[int]) -> None:
    for year in range(2027, 2040):
        render_still(SPEC, None, SIZE, year)
    assert len(still_module._STILLS) <= 4


@pytest.mark.parametrize(("utc", "year"), [
    (datetime(2027, 1, 1, 3, 0, tzinfo=timezone.utc), 2027),  # still December at home
    (datetime(2027, 2, 1, 12, 0, tzinfo=timezone.utc), 2028),
])
async def test_the_preview_and_the_one_off_frame_greet_the_homes_coming_year(tmp_path, monkeypatch, utc, year) -> None:
    cfg = make_cfg(crop=False).model_copy(update={"output_size": SizeConfig(w=SIZE, h=SIZE),
                                                  "state_path": str(tmp_path / "state.json")})
    path = tmp_path / "settings.json"
    SettingsStore(path, cfg).save(0, validate(parse_patch(raw(sources=[new_year_source()], rules=[],
                                                              activities=[])), cfg, {}, None))
    store = SettingsStore(path, cfg)
    drawn: list[int | None] = []
    def stand_in(spec, song, size, y=None) -> RenderResult:
        drawn.append(y)
        return RenderResult(Image.new("RGB", (size, size)), None, ())

    monkeypatch.setattr("director.card.service.render_still", stand_in)
    monkeypatch.setattr(still_module, "render_still", stand_in)
    kit = build_card_kit(cfg, StubHa(), FakeClock(utc), store, {}, MagicMock(), "test", pool=inline_pool())
    source_id = store.current().sources[0].id
    await kit.preview(source_id)
    kit.frame(source_id)
    assert drawn == [year, year]
