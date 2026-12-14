"""The card kit follows the live location: previews rebuild on a zone change, feeds built later read the new zone."""

from __future__ import annotations

import inspect
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from PIL import Image, ImageChops

from director.card.header.renderer import HeaderedRenderer, LiveRenderer
from director.card.header.tokens import RESERVE
from director.card.render import CardRenderer
from director.card.service import with_header
from director.config import LocationConfig
from tests.card_scenes import SCENES
from tests.fakes import FakeClock
from tests.test_np_feed import FakeLive

SIZE = 544
NOW = datetime(2026, 12, 7, 2, 14, 45, tzinfo=timezone.utc)  # 9:14 PM New York, 7:14 PM Denver
HOME = LocationConfig(lat=41.0, lon=-122.4, tz="America/New_York")
MOVED = LocationConfig(lat=41.2, lon=-122.6, tz="America/Denver")


class Here:
    """A mutable LocationSource."""

    def __init__(self, loc: LocationConfig = HOME) -> None:
        self.loc = loc

    def __call__(self) -> LocationConfig:
        return self.loc


class FakeInner:
    def __init__(self, tz: str) -> None:
        self.tz = tz
        self.calls: list[tuple] = []

    def render(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.tz


def test_a_live_renderer_builds_for_the_zone_and_rebuilds_only_when_it_changes():
    here, built = Here(), []

    def factory(zone: ZoneInfo):
        built.append(zone.key)
        return FakeInner(zone.key)

    live = LiveRenderer(factory, here)
    assert live.render(1, x=2) == "America/New_York"
    live.render(3)
    assert built == ["America/New_York"]
    here.loc = LocationConfig(lat=41.5, lon=-122.0, tz="America/New_York")  # moved, same zone
    live.render(4)
    assert built == ["America/New_York"]
    here.loc = MOVED
    assert live.render(5) == "America/Denver"
    assert built == ["America/New_York", "America/Denver"]


def test_a_live_renderer_covers_every_public_method_of_a_headered_renderer():
    public = {name for name, _ in inspect.getmembers(HeaderedRenderer, inspect.isfunction)
              if not name.startswith("_")}
    assert public <= {name for name, _ in inspect.getmembers(LiveRenderer, inspect.isfunction)}


def test_a_live_renderer_hands_the_header_calls_to_the_current_renderer():
    here = Here()
    live = LiveRenderer(lambda zone: with_header(CardRenderer(SIZE, zone), zone), here)
    ny_key = live.header_key(NOW)
    assert live.with_clock(False) is not live and isinstance(live.with_clock(False), HeaderedRenderer)
    assert live.repaint(NOW) is None  # nothing rendered yet
    assert live.header_animating(NOW) is False and live.header_next_change(NOW) is None
    assert live.header_shown(ny_key) == live.header_shown(live.header_key(NOW))
    remove = live.add_header_listener(lambda: None)
    remove()


def band(image: Image.Image) -> Image.Image:
    return image.crop((0, 0, image.width, RESERVE))


def build_kit(here: Here, tmp_path):
    from director.__main__ import build_card_kit

    cfg = SimpleNamespace(location=HOME, output_size=None, state_path=str(tmp_path / "state.json"), map_tiles=None,
                          logo_hosts=("a.espncdn.com",))
    return build_card_kit(cfg, MagicMock(), FakeClock(NOW), MagicMock(), {}, MagicMock(), "test",
                          now_playing=FakeLive(), location=here)


def render_preview(renderer) -> Image.Image:
    scene = SCENES["nomap-many"]
    result = renderer.render(scene.card, scene.ha, NOW, image=None, tile=lambda z, x, y: None,
                             map_tiles=scene.map_tiles, api_key=None)
    return result.image.convert("RGB")


def test_the_preview_renderer_shows_the_new_wall_time_after_a_location_change(tmp_path):
    here = Here()
    kit = build_kit(here, tmp_path)
    before = band(render_preview(kit.renderer))
    here.loc = MOVED
    after = band(render_preview(kit.renderer))
    denver = band(render_preview(with_header(CardRenderer(1088, MOVED.zone), MOVED.zone)))
    assert ImageChops.difference(before, after).getbbox() is not None  # 9:14 became 7:14
    assert ImageChops.difference(after, denver).getbbox() is None  # exactly a renderer built for Denver


async def test_a_test_card_feed_built_after_a_change_reads_the_new_zone(tmp_path):
    here = Here()
    kit = build_kit(here, tmp_path)
    async def frame() -> bytes:
        feed = kit.test_card()
        await feed.start()
        try:
            return feed.frame_bytes()
        finally:
            await feed.stop()

    before = await frame()
    here.loc = MOVED
    after = await frame()
    assert before != after
