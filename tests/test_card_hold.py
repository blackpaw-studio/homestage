"""The hold card: a fixed dark card spliced in while a source reconnects."""

import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from director.card.hold_card import HOLD_CARD_ID, hold_card_feed
from director.card.render import CardRenderer
from tests.fakes import FakeClock

NY = ZoneInfo("America/New_York")
T0 = datetime(2026, 12, 7, 1, 21, tzinfo=timezone.utc)
SIZE = 272  # production renders 1088²; a quarter keeps the test fast and the layout identical


class Recording(CardRenderer):
    def __init__(self, size):
        super().__init__(size, NY)
        self.contents = []

    def render(self, *args, **kwargs):
        result = super().render(*args, **kwargs)
        self.contents.append(result.content)
        return result


async def frame(label: str, renderer=None) -> bytes:
    feed = hold_card_feed(renderer or CardRenderer(SIZE, NY), FakeClock(T0), lambda: NY, label)
    await feed.start()
    try:
        return feed.frame_bytes()
    finally:
        await feed.stop()


def test_the_reserved_id_can_never_be_a_saved_source():
    assert not re.fullmatch(r"^[a-z0-9]+(?:-[a-z0-9]+)*$", HOLD_CARD_ID)


async def test_the_card_names_the_source_and_says_it_is_reconnecting():
    renderer = Recording(SIZE)
    data = await frame("Harbor camera", renderer)
    assert len(data) == SIZE * SIZE * 3
    content = renderer.contents[-1]
    assert content.title == "Harbor camera"
    assert [f.value for f in content.fields] == ["Reconnecting…"]


async def test_one_label_always_draws_the_same_frame_and_two_labels_differ():
    assert await frame("Harbor camera") == await frame("Harbor camera")
    assert await frame("Harbor camera") != await frame("Sky")
