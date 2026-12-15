"""The production card kit runs every feed it builds on the render pool it was given."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from director.__main__ import build_card_kit
from director.card.test_card import TEST_CARD_ID
from director.config import RetryConfig
from director.rules import CardSource
from director.settings import EffectiveSettings
from tests.card_scenes import DELIVERY, DELIVERY_ENTITIES, TZ, FakeHaView
from tests.fakes import FakeClock
from tests.render_fakes import inline_counting_pool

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
