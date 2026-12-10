"""Characterization: today's runner behaviour, pinned call by call, with seamless switching off.

Recorded on main before seamless switching existed. It must stay green, unedited, while the
`hls.seamless_switch` flag is off: rotation, a take-over preempting it, a mid-play source failure
and its retry, and a receiver stop that dismisses the whole rotation.
"""

from director.end_reason import EndReason
from director.settings import EffectiveSettings
from tests.fakes import FakeRemuxer, FakeSender, FakeSession
from tests.test_runner import FRI, HARBOR, NOISE, RETRY, SKY, Harness, at, rule

DAY = {"type": "schedule", "days": ["fri"], "start": "10:00", "end": "23:00"}
SLOT = 5 * 60
TAKEOVER = rule("alarm", {"type": "ha_state", "entity_id": NOISE, "match": {"equals": "on"}, "hold_after_min": 1},
                source_id="camera")


class _Trace:
    def __init__(self) -> None:
        self.events: list[tuple] = []


class _RecordingRemuxer(FakeRemuxer):
    def __init__(self, trace: _Trace) -> None:
        super().__init__()
        self._trace = trace

    async def start(self, params) -> str:
        self._trace.events.append(("start", type(params).__name__, getattr(params, "source_url", None)))
        return await super().start(params)

    async def stop(self) -> None:
        self._trace.events.append(("stop",))
        await super().stop()


class _RecordingSession(FakeSession):
    def __init__(self, url: str, trace: _Trace) -> None:
        super().__init__(url)
        self._trace = trace

    async def stop(self) -> None:
        self._trace.events.append(("session_stop",))
        await super().stop()


class _RecordingSender(FakeSender):
    def __init__(self, trace: _Trace) -> None:
        super().__init__()
        self._trace = trace

    async def play(self, url: str) -> FakeSession:
        self.calls += 1
        self._trace.events.append(("play",))
        session = _RecordingSession(url, self._trace)
        self.sessions.append(session)
        return session


def _settings() -> EffectiveSettings:
    rules = (TAKEOVER, rule("a", DAY, source_id="camera", mode="rotate"), rule("b", DAY, source_id="sky", mode="rotate"))
    return EffectiveSettings(enabled=True, retry=RETRY, sources=(HARBOR, SKY), rules=rules, rotate_interval_s=300)


def _mark(trace: _Trace, h: Harness, label: str) -> None:
    status = h.status()
    cur = status["current"]
    show = status["last_show"]
    suppressed = tuple(sorted(s["rule_id"] for s in status["paused"]["suppressed"]))
    trace.events.append((label, status["state"], None if cur is None else cur["rule_id"],
                         None if show is None else (show["reason"], show["rule_id"], show["source_id"]), suppressed))


async def _run(tmp_path) -> list[tuple]:
    trace = _Trace()
    sender, remuxer = _RecordingSender(trace), _RecordingRemuxer(trace)
    async with Harness(tmp_path, sender=sender, remuxer=remuxer, value=_settings(), start=at(FRI, 12)) as h:
        _mark(trace, h, "open")
        for i in range(4):  # two full rotation cycles: a, b, a, b, then a again
            await h.clock.advance(SLOT)
            _mark(trace, h, f"slot{i + 1}")
        h.ha.set(NOISE, "on")
        await h.clock.advance(1)
        _mark(trace, h, "takeover")
        h.ha.set(NOISE, "off")
        await h.clock.advance(60)
        _mark(trace, h, "takeover_held_end")
        remuxer.fail("ffmpeg exited")
        await h.clock.advance(1)
        _mark(trace, h, "source_failed")
        await h.clock.advance(15)
        _mark(trace, h, "retried")
        sender.sessions[-1].end(EndReason.RECEIVER_STOPPED)
        await h.clock.advance(1)
        _mark(trace, h, "receiver_stopped")
        await h.clock.advance(SLOT)
        _mark(trace, h, "after")
    return trace.events


EXPECTED: list[tuple] = [
    ('stop',),
    ('start', 'StreamParams', 'https://cam.example/x.m3u8'),
    ('play',),
    ('open', 'playing', 'a', None, ()),
    ('session_stop',),
    ('stop',),
    ('start', 'StreamParams', 'rtsp://sky.lan/x'),
    ('play',),
    ('slot1', 'playing', 'b', ('window_closed', 'a', 'camera'), ()),
    ('session_stop',),
    ('stop',),
    ('start', 'StreamParams', 'https://cam.example/x.m3u8'),
    ('play',),
    ('slot2', 'playing', 'a', ('window_closed', 'b', 'sky'), ()),
    ('session_stop',),
    ('stop',),
    ('start', 'StreamParams', 'rtsp://sky.lan/x'),
    ('play',),
    ('slot3', 'playing', 'b', ('window_closed', 'a', 'camera'), ()),
    ('session_stop',),
    ('stop',),
    ('start', 'StreamParams', 'https://cam.example/x.m3u8'),
    ('play',),
    ('slot4', 'playing', 'a', ('window_closed', 'b', 'sky'), ()),
    ('takeover', 'playing', 'alarm', ('window_closed', 'b', 'sky'), ()),
    ('session_stop',),
    ('stop',),
    ('start', 'StreamParams', 'rtsp://sky.lan/x'),
    ('play',),
    ('takeover_held_end', 'playing', 'b', ('window_closed', 'alarm', 'camera'), ()),
    ('session_stop',),
    ('stop',),
    ('source_failed', 'retrying', 'b', ('connection_lost', 'b', 'sky'), ()),
    ('stop',),
    ('start', 'StreamParams', 'rtsp://sky.lan/x'),
    ('play',),
    ('retried', 'playing', 'b', ('connection_lost', 'b', 'sky'), ()),
    ('session_stop',),
    ('stop',),
    ('receiver_stopped', 'idle', None, ('receiver_stopped', 'b', 'sky'), ('a', 'b')),
    ('after', 'idle', None, ('receiver_stopped', 'b', 'sky'), ('a', 'b')),
    ('stop',),
]


async def test_flag_off_runner_trace_is_unchanged(tmp_path):
    assert await _run(tmp_path) == EXPECTED
