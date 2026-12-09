"""CameraPoll: the last good camera still, kept through short outages and dropped after a minute."""

from datetime import datetime, timedelta, timezone

from PIL import Image

from director.card.camera_poll import CAMERA_STALE_S, CameraPoll
from tests.fakes import FakeClock

T0 = datetime(2026, 12, 9, 19, 29, tzinfo=timezone.utc)


class Fetch:
    def __init__(self) -> None:
        self.ok = True
        self.raises = False
        self.calls = 0

    async def __call__(self) -> Image.Image | None:
        self.calls += 1
        if self.raises:
            raise RuntimeError("boom")
        return Image.new("RGBA", (8, 8)) if self.ok else None


def make():
    clock, fetch = FakeClock(T0), Fetch()
    return CameraPoll(fetch, clock), fetch, clock


async def test_a_success_sets_the_image_and_stamps_the_time_of_the_fetch():
    poll, _, clock = make()
    await clock.advance(7)
    assert await poll.tick() is True
    assert poll.current.at == T0 + timedelta(seconds=7)
    assert poll.current.image.size == (8, 8)


async def test_a_failure_before_any_success_changes_nothing():
    poll, fetch, _ = make()
    fetch.ok = False
    assert await poll.tick() is False
    assert poll.current is None


async def test_a_failure_keeps_the_last_good_image_until_the_stale_limit():
    poll, fetch, clock = make()
    await poll.tick()
    good = poll.current
    fetch.ok = False
    await clock.advance(CAMERA_STALE_S - 1)
    assert await poll.tick() is False
    assert poll.current is good


async def test_a_failure_at_the_stale_limit_drops_the_image_once():
    poll, fetch, clock = make()
    await poll.tick()
    fetch.ok = False
    await clock.advance(CAMERA_STALE_S)
    assert await poll.tick() is True
    assert poll.current is None
    assert await poll.tick() is False  # already dropped: nothing changed


async def test_a_success_after_a_drop_restores_an_image_stamped_with_that_fetch():
    poll, fetch, clock = make()
    await poll.tick()
    fetch.ok = False
    await clock.advance(CAMERA_STALE_S + 5)
    await poll.tick()
    fetch.ok = True
    await clock.advance(5)
    assert await poll.tick() is True
    assert poll.current.at == T0 + timedelta(seconds=CAMERA_STALE_S + 10)


async def test_the_kept_image_keeps_the_time_of_its_own_fetch_through_failures():
    poll, fetch, clock = make()
    await poll.tick()
    fetch.ok = False
    await clock.advance(30)
    await poll.tick()
    assert poll.current.at == T0


async def test_a_fetch_that_raises_counts_as_a_failure_and_still_ages_out_the_image():
    poll, fetch, clock = make()
    await poll.tick()
    fetch.raises = True
    await clock.advance(CAMERA_STALE_S - 1)
    assert await poll.tick() is False and poll.current is not None
    await clock.advance(1)
    assert await poll.tick() is True and poll.current is None
