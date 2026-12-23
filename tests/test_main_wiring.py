"""The production card kit runs every feed it builds on the render pool it was given."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from types import MappingProxyType, SimpleNamespace
from unittest.mock import MagicMock

from PIL import Image

from director.__main__ import build_card_kit
from director.app_icons.resolver import IconResolver, TaskSpawner
from director.app_icons.uploads import IconUploads
from director.card.render_pool import RenderPool
from director.card.test_card import TEST_CARD_ID
from director.activities.model import Activity
from director.config import RetryConfig
from director.rules import CardSource, NowPlaying, NowPlayingSource
from director.ha import EntityData
from director.settings import EffectiveSettings
from tests.card_scenes import DELIVERY, DELIVERY_ENTITIES, TZ, FakeHaView
from tests.fakes import FakeClock, settle
from tests.render_fakes import inline_counting_pool
from tests.test_np_feed import PLAYING, FakeLive

START = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
CARD = CardSource(id="delivery", name="Delivery", kind="card", card=DELIVERY)


class Ha(FakeHaView):
    def add_listener(self, listener):
        return lambda: None


async def test_card_kit_feeds_use_render_pool(tmp_path) -> None:
    cfg = SimpleNamespace(location=SimpleNamespace(zone=TZ, tz=TZ.key), output_size=None,
                          state_path=str(tmp_path / "state.json"), map_tiles=None, logo_hosts=())
    settings = MagicMock()
    settings.current.return_value = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(CARD,), rules=())
    pool = inline_counting_pool()
    kit = build_card_kit(cfg, Ha(entities=DELIVERY_ENTITIES), FakeClock(START), settings, {}, MagicMock(), "test",
                         pool=pool)
    for feed in (kit.feed("delivery"), kit.hold_feed("Den"), kit.feed(TEST_CARD_ID)):
        await feed.start()
        await feed.stop()
    assert pool.submitted == ["card", "card", "card"]


class NeedsFetchLookup:
    """An iTunes lookup whose record is past its TTL: it has an icon, and every look queues a refetch."""

    def __init__(self) -> None:
        self.icon_image = Image.new("RGB", (64, 64), (220, 30, 30))
        self.fetched: list[str] = []

    def country(self) -> str:
        return "us"

    def icon(self, bundle_id: str) -> Image.Image | None:
        return self.icon_image

    def cached(self, bundle_id: str) -> bool:
        return True

    def png(self, bundle_id: str) -> bytes | None:
        return None

    def needs_fetch(self, bundle_id: str) -> bool:
        return True

    async def fetch(self, bundle_id: str) -> None:
        self.fetched.append(bundle_id)


async def test_now_playing_icons_resolve_on_the_loop_never_on_a_render_thread(tmp_path) -> None:
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="render")
    spawner, lookup = TaskSpawner(), NeedsFetchLookup()
    resolver = IconResolver(IconUploads(tmp_path / "uploads"), lookup, spawner.spawn, FakeClock(START))
    threads: list[str] = []

    def icons(bundle_id: str | None) -> Image.Image | None:
        threads.append(threading.current_thread().name)
        return resolver.icon_for(bundle_id)

    live = FakeLive()
    live.states = {"den": replace(PLAYING, app_id="com.example.player")}
    np_source = NowPlayingSource(id="den-np", name="Den", kind="now_playing", now_playing=NowPlaying(device_id="den"))
    cfg = SimpleNamespace(location=SimpleNamespace(zone=TZ, tz=TZ.key), output_size=None,
                          state_path=str(tmp_path / "state.json"), map_tiles=None, logo_hosts=())
    settings = MagicMock()
    settings.current.return_value = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(np_source,),
                                                      rules=())
    kit = build_card_kit(cfg, Ha(entities={}), FakeClock(START), settings, {}, MagicMock(), "test",
                         now_playing=live, icons=icons, pool=RenderPool(executor))
    try:
        feed = kit.feed("den-np")
        await feed.start()
        await feed.stop()
        await kit.preview("den-np")
        await settle()
        assert threads and set(threads) == {threading.current_thread().name}  # the loop's thread only
        assert set(lookup.fetched) == {"com.example.player"}  # the due refetches ran, on the loop
        assert resolver.pending() == 0
    finally:
        await spawner.close()
        executor.shutdown(wait=True, cancel_futures=True)


async def test_every_renderer_of_the_kit_shows_the_same_alert_after_a_dwell(tmp_path) -> None:
    alerts = [{"id": name, "event": name, "severity": severity, "headline": None, "onset": None, "ends": None,
               "sent": None} for name, severity in (("Flood", "Severe"), ("Wind", "Moderate"))]
    nws = Ha(entities={"nws.alerts": EntityData("2", MappingProxyType({"alerts": alerts}))})
    watched = Activity(id="alerts", name="Alerts", enabled=True, entity="nws.alerts",
                       template={"type": "alert", "min_severity": "Moderate"})
    cfg = SimpleNamespace(location=SimpleNamespace(zone=TZ, tz=TZ.key), output_size=None,
                          state_path=str(tmp_path / "state.json"), map_tiles=None, logo_hosts=())
    settings = MagicMock()
    settings.current.return_value = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(CARD,), rules=(),
                                                      activities=(watched,))
    clock = FakeClock(START)
    kit = build_card_kit(cfg, Ha(entities=DELIVERY_ENTITIES), clock, settings, {}, MagicMock(), "test",
                         virtual={"nws": nws})
    first, second, third = kit.new_renderer(), kit.new_header_renderer(), kit.new_panel_renderer()
    shown = lambda renderer: renderer.header_key(clock.now()).alert.shown.event
    assert shown(first) == "Flood"
    await clock.advance(settings.current().compact_rotate_s)
    assert (shown(second), shown(third), shown(first)) == ("Wind", "Wind", "Wind")
