"""The background task supervisor: restart with capped backoff on the injected clock, never on cancel."""

import asyncio
import logging
from datetime import datetime, timezone

import pytest

from director.supervisor import supervise
from tests.fakes import FakeClock, settle

T0 = datetime(2026, 12, 5, 20, 0, tzinfo=timezone.utc)


class Flaky:
    """A background loop that fails when told to and otherwise runs until cancelled."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.starts: list[float] = []
        self.broken = True
        self._fail: asyncio.Future | None = None

    async def run(self) -> None:
        self.starts.append(self.clock.monotonic())
        if self.broken:
            raise ValueError("boom")
        self._fail = asyncio.get_running_loop().create_future()
        await self._fail

    def fail(self) -> None:
        self._fail.set_exception(ValueError("boom"))


@pytest.fixture
async def rig():
    clock = FakeClock(T0)
    flaky = Flaky(clock)
    task = asyncio.create_task(supervise("flaky", flaky.run, clock))
    await settle()
    yield clock, flaky, task
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def gaps(starts: list[float]) -> list[float]:
    return [b - a for a, b in zip(starts, starts[1:])]


async def test_a_failing_task_restarts_with_doubling_backoff_capped_at_60_seconds(rig):
    clock, flaky, _ = rig
    await clock.advance(1 + 2 + 4 + 8 + 16 + 32 + 60 + 60)
    assert gaps(flaky.starts) == [1, 2, 4, 8, 16, 32, 60, 60]


async def test_the_failure_is_logged_with_its_traceback_and_credentials_masked(caplog):
    async def run() -> None:
        raise ValueError("cannot open rtsp://admin:hunter2@cam.lan/x")

    clock = FakeClock(T0)
    with caplog.at_level(logging.ERROR):
        task = asyncio.create_task(supervise("cameras", run, clock))
        await settle()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert "cameras" in caplog.text and "Traceback" in caplog.text and "ValueError" in caplog.text
    assert "hunter2" not in caplog.text


async def test_a_task_that_ran_well_for_a_while_starts_the_backoff_over(rig):
    clock, flaky, _ = rig
    await clock.advance(1 + 2 + 4)
    flaky.broken = False
    await clock.advance(8)  # the fifth start stays up
    await clock.advance(3600)
    flaky.fail()
    await clock.advance(1)
    assert flaky.starts[-1] - flaky.starts[-2] == 3601


async def test_cancelling_ends_the_supervisor_without_a_restart(rig):
    clock, flaky, task = rig
    flaky.broken = False
    await clock.advance(1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await clock.advance(120)
    assert len(flaky.starts) == 2


async def test_a_task_that_returns_is_not_restarted():
    calls = []

    async def once() -> None:
        calls.append(1)

    await supervise("seed", once, FakeClock(T0))
    assert calls == [1]
