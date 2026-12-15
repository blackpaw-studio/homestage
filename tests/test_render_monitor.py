"""RenderMonitor: loop lag and render timing, summarized once a window, a lag warning at most once a minute."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone

from director.render_monitor import RenderMonitor, summarize
from tests.fakes import FakeClock

T0 = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)


class LateClock(FakeClock):
    """A FakeClock whose sleeps wake `late(start)` seconds after they were due, like a loop busy with a render."""

    def __init__(self, late: Callable[[float], float]) -> None:
        super().__init__(T0)
        self._late = late

    async def sleep(self, seconds: float) -> None:
        await super().sleep(seconds + self._late(self.monotonic()))


class Logger:
    def __init__(self) -> None:
        self.infos: list[str] = []
        self.warnings: list[str] = []

    def info(self, msg: str, *args: object) -> None:
        self.infos.append(msg % args)

    def warning(self, msg: str, *args: object) -> None:
        self.warnings.append(msg % args)


async def running(monitor: RenderMonitor) -> asyncio.Task[None]:
    task = asyncio.create_task(monitor.run())
    await asyncio.sleep(0)
    return task


async def stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_summary_every_window() -> None:
    clock, log = LateClock(lambda start: 0.0), Logger()
    monitor = RenderMonitor(clock, log, tick_s=10.0, window_s=300.0)
    task = await running(monitor)
    monitor.record("card", 0.12)
    monitor.record("delivery", 0.08)
    await clock.advance(299.0)
    assert log.infos == []
    await clock.advance(1.0)
    assert len(log.infos) == 1
    assert "card n=1 p95=120ms max=120ms" in log.infos[0] and "delivery n=1" in log.infos[0]
    await clock.advance(300.0)
    assert len(log.infos) == 2
    assert "card n=0" in log.infos[1]  # the window reset
    await stop(task)


async def test_lag_is_how_late_the_probe_woke() -> None:
    clock, log = LateClock(lambda start: 0.04 if start < 30 else 0.0), Logger()
    monitor = RenderMonitor(clock, log, tick_s=10.0, window_s=60.0)
    task = await running(monitor)
    await clock.advance(61.0)
    assert "lag p50=0ms p95=40ms max=40ms" in log.infos[0]
    await stop(task)


async def test_lag_warning_rate_limited() -> None:
    def late_at(*starts: float) -> Callable[[float], float]:
        return lambda start: 0.3 if any(s <= start < s + 1.0 for s in starts) else 0.0

    for apart, warnings in ((30.0, 1), (61.0, 2)):
        clock, log = LateClock(late_at(10.0, 10.0 + apart)), Logger()
        task = await running(RenderMonitor(clock, log, tick_s=1.0))  # a coarse probe keeps the test quick
        await clock.advance(80.0)
        await stop(task)
        assert len(log.warnings) == warnings, (apart, log.warnings)
        assert "300ms" in log.warnings[0]


def test_summarize_percentiles() -> None:
    lags = [i / 1000 for i in range(1, 101)]  # 1..100 ms
    line = summarize(lags, {"card": [0.05, 0.1, 0.17], "np": [0.02]})
    assert "lag p50=50ms p95=95ms max=100ms" in line
    assert "card n=3 p95=170ms max=170ms" in line
    assert "np n=1 p95=20ms max=20ms" in line
    assert "preview n=0" in line and "header_repaint n=0" in line


def test_a_quiet_window_summarizes_without_samples() -> None:
    assert "lag n=0" in summarize([], {})


def test_the_summary_covers_renders_recorded_so_far() -> None:
    monitor = RenderMonitor(FakeClock(T0))
    monitor.record("preview", 0.2)
    assert "preview n=1 p95=200ms" in monitor.summary()
