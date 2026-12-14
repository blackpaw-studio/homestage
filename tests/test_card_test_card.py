"""The setup wizard's built-in test card: a fixed card about the receiver being tested."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from director.card.render import CardRenderer
from director.card.test_card import TEST_CARD_ID, TestCardInfo, test_card_feed
from director.map_tiles import MapTiles
from tests.fakes import FakeClock

NY = ZoneInfo("America/New_York")
T0 = datetime(2026, 12, 7, 1, 21, 37, tzinfo=timezone.utc)  # 8:21:37 PM in New York


class Recording(CardRenderer):
    def __init__(self, size):
        super().__init__(size, NY)
        self.contents = []

    def render(self, *args, **kwargs):
        result = super().render(*args, **kwargs)
        self.contents.append(result.content)
        return result


def test_the_reserved_id_can_never_be_a_saved_source():
    import re

    assert not re.fullmatch(r"^[a-z0-9]+(?:-[a-z0-9]+)*$", TEST_CARD_ID)


async def test_the_card_names_the_pairing_the_address_and_the_time_without_seconds():
    renderer = Recording(272)
    clock = FakeClock(T0)
    feed = test_card_feed(renderer, clock, lambda: NY, lambda: TestCardInfo("HomeStage (test)", "192.0.2.15"))
    await feed.start()
    try:
        assert len(feed.frame_bytes()) == 272 * 272 * 3
        content = renderer.contents[-1]
        assert content.title == "HomeStage is connected"
        assert [(f.label, f.value) for f in content.fields] == [
            ("Paired as", "HomeStage (test)"), ("Streaming from", "192.0.2.15"), ("Sent at", "8:21 PM")]
        assert content.highlight == 2 and not content.waiting
        await clock.advance(60)
        assert renderer.contents[-1].image  # the badge is drawn by the time the clock ticks
        assert renderer.contents[-1].fields[2].value == "8:22 PM"
    finally:
        await feed.stop()


async def test_cardkit_routes_the_reserved_id_to_the_test_card():
    from director.card.service import CardKit
    from director.settings import EffectiveSettings
    from director.config import RetryConfig

    renderer = Recording(272)
    clock = FakeClock(T0)
    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(), rules=(),
                                 map_tiles=MapTiles("https://t.example/{z}/{x}/{y}.png", "© T"))
    kit = CardKit(renderer=renderer, ha=None, images=None, tiles=None, clock=clock, settings=lambda: settings,
                  key_env=None, environ={},
                  test_card=lambda: test_card_feed(renderer, clock, lambda: NY, lambda: TestCardInfo("Stage", "192.0.2.15")))
    feed = kit.feed(TEST_CARD_ID)
    await feed.start()
    await feed.stop()
    assert renderer.contents[-1].fields[0].value == "Stage"


async def test_the_time_follows_a_zone_change_while_the_feed_runs():
    zone = {"now": NY}
    renderer = Recording(272)
    clock = FakeClock(T0)
    feed = test_card_feed(renderer, clock, lambda: zone["now"], lambda: TestCardInfo("Stage", "192.0.2.15"))
    await feed.start()
    try:
        assert renderer.contents[-1].fields[2].value == "8:21 PM"
        zone["now"] = ZoneInfo("America/Denver")
        await clock.advance(60)
        assert renderer.contents[-1].fields[2].value == "6:22 PM"
    finally:
        await feed.stop()
