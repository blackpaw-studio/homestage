"""Test doubles: a fake clock and a fake ffmpeg process. No real time, no subprocess."""

from __future__ import annotations

import asyncio
import heapq
import itertools
import os
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from pyatv.protocols.raop.protocols.observer import PLAYBACK_OBSERVER
from pyatv.support.state_producer import StateProducer

SETTLE_ROUNDS = 50  # event-loop turns that let woken tasks run to their next await


async def settle() -> None:
    for _ in range(SETTLE_ROUNDS):
        await asyncio.sleep(0)


class FakeClock:
    """Wall and monotonic time that only move when a test calls advance()."""

    def __init__(self, start: datetime) -> None:
        self._start = start
        self._mono = 0.0
        self._sleepers: list[tuple[float, int, asyncio.Future]] = []
        self._seq = itertools.count()

    def now(self) -> datetime:
        return self._start + timedelta(seconds=self._mono)

    def monotonic(self) -> float:
        return self._mono

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        fut = asyncio.get_running_loop().create_future()
        heapq.heappush(self._sleepers, (self._mono + seconds, next(self._seq), fut))
        await fut

    async def advance(self, seconds: float) -> None:
        """Move time forward, waking sleepers in deadline order."""
        target = self._mono + seconds
        await settle()
        while self._sleepers and self._sleepers[0][0] <= target:
            deadline, _, fut = heapq.heappop(self._sleepers)
            self._mono = max(self._mono, deadline)
            if not fut.done():
                fut.set_result(None)
            await settle()
        self._mono = target
        await settle()

    async def advance_to(self, moment: datetime) -> None:
        await self.advance(max(0.0, (moment - self.now()).total_seconds()))


class FakeStdin:
    """A subprocess stdin pipe: records writes; `broken` makes the next write fail like a dead reader."""

    def __init__(self) -> None:
        self.writes: list[bytes] = []
        self.closed = False
        self.broken = False

    def write(self, data: bytes) -> None:
        if self.closed:
            raise RuntimeError("write after close")
        if self.broken:
            raise BrokenPipeError(32, "Broken pipe")
        self.writes.append(bytes(data))

    async def drain(self) -> None:
        if self.broken:
            raise ConnectionResetError("Connection lost")

    def close(self) -> None:
        self.closed = True

    def is_closing(self) -> bool:
        return self.closed

    async def wait_closed(self) -> None:
        return None


class FakeProcess:
    """Looks enough like asyncio.subprocess.Process; writes HLS output on cue."""

    def __init__(self, argv: tuple[str, ...], cwd: str, ignore_term: bool = False, stdin: bool = False,
                 pass_fds: tuple[int, ...] = ()) -> None:
        self.argv = argv
        self.cwd = Path(cwd)
        self.ignore_term = ignore_term
        self.returncode: int | None = None
        self.signals: list[str] = []
        self.stderr = None
        self.stdin = FakeStdin() if stdin else None
        self._exited = asyncio.get_running_loop().create_future()
        self._segments = 0
        # The child's own copies of the fds it was passed, by the parent's fd number; closed when it exits.
        self.fds = {fd: os.dup(fd) for fd in pass_fds}

    def write_segments(self, count: int = 1) -> None:
        (self.cwd / "init.mp4").write_bytes(b"init")
        for _ in range(count):
            (self.cwd / f"index{self._segments}.m4s").write_bytes(b"seg")
            self._segments += 1
        lines = ["#EXTM3U", "#EXT-X-VERSION:7", '#EXT-X-MAP:URI="init.mp4"']
        for i in range(max(0, self._segments - 6), self._segments):
            lines += ["#EXTINF:2.0,", f"index{i}.m4s"]
        (self.cwd / "index.m3u8").write_text("\n".join(lines) + "\n")

    def exit(self, code: int) -> None:
        if self.returncode is None:
            self.returncode = code
            self._exited.set_result(code)
            for fd in self.fds.values():
                os.close(fd)

    def terminate(self) -> None:
        self.signals.append("TERM")
        if not self.ignore_term:
            self.exit(-15)

    def kill(self) -> None:
        self.signals.append("KILL")
        self.exit(-9)

    async def wait(self) -> int:
        return await asyncio.shield(self._exited)


class FakeSpawn:
    """Replacement for asyncio.create_subprocess_exec."""

    def __init__(self, ignore_term: bool = False) -> None:
        self.ignore_term = ignore_term
        self.processes: list[FakeProcess] = []
        self.kwargs: list[dict] = []

    async def __call__(self, *argv: str, **kwargs) -> FakeProcess:
        proc = FakeProcess(argv, kwargs["cwd"], self.ignore_term,
                           stdin=kwargs.get("stdin") == asyncio.subprocess.PIPE,
                           pass_fds=tuple(kwargs.get("pass_fds", ())))
        self.processes.append(proc)
        self.kwargs.append(kwargs)
        return proc

    @property
    def last(self) -> FakeProcess:
        return self.processes[-1]


class FakeSession:
    def __init__(self, url: str) -> None:
        self.url = url
        self.ended: asyncio.Future = asyncio.get_running_loop().create_future()
        self.stops = 0
        self.cancel_on_stop = True

    @property
    def open(self) -> bool:
        return self.stops == 0

    def end(self, reason) -> None:
        self.ended.set_result(reason)

    def report_source_failure(self, detail: str, terminal: bool = True) -> None:
        from director.end_reason import EndReason

        self.source_failures = [*getattr(self, "source_failures", []), (detail, terminal)]
        if terminal and self.stops == 0 and not self.ended.done():
            self.ended.set_result(EndReason.CONNECTION_LOST)

    async def stop(self) -> None:
        self.stops += 1
        if self.cancel_on_stop and not self.ended.done():
            self.ended.cancel()


class FakeSender:
    """play() pops the next scripted outcome: None = success, an exception = raise."""

    def __init__(self, outcomes: list | None = None) -> None:
        self.outcomes = list(outcomes or [])
        self.sessions: list[FakeSession] = []
        self.calls = 0

    async def play(self, url: str) -> FakeSession:
        self.calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome is not None:
            raise outcome
        session = FakeSession(url)
        self.sessions.append(session)
        return session

    @property
    def open_sessions(self) -> list[FakeSession]:
        return [s for s in self.sessions if s.open]


class FakeRemuxer:
    def __init__(self) -> None:
        self.running = False
        self.starts = 0
        self.stops = 0
        self.failed: asyncio.Future = asyncio.get_running_loop().create_future()
        self.params: list = []

    async def start(self, params) -> str:
        self.starts += 1
        self.params.append(params)
        self.failed = asyncio.get_running_loop().create_future()
        self.running = True
        return "http://192.168.1.10:8765/index.m3u8"

    def fail(self, reason: str) -> None:
        self.failed.set_result(reason)

    async def stop(self) -> None:
        self.stops += 1
        self.running = False
        if not self.failed.done():
            self.failed.cancel()


class FakeStream:
    """Stands in for atv.stream.play_url running the patched player."""

    def __init__(self, fail: BaseException | None = None, foreign_playing: bool = False,
                 confirm: bool = True, confirm_on_resend: bool = False,
                 confirm_early: bool = False) -> None:
        self.fail = fail
        self.foreign_playing = foreign_playing
        self.confirm = confirm  # receiver reports state=Playing right after setRate
        self.confirm_on_resend = confirm_on_resend  # ... or only after a re-sent setRate
        self.confirm_early = confirm_early  # ... or before on_playing (setRate response gap)
        self.rate_calls: list[float] = []
        self.observer = None
        self.cancelled = False
        self.finish = asyncio.get_running_loop().create_future()

    def report_playing(self) -> None:
        self.observer.on_now_playing("com.apple.TVAirPlay", "Playing")

    async def set_rate(self, rate: float) -> int:
        self.rate_calls.append(rate)
        if self.confirm_on_resend:
            self.report_playing()
        return 200

    async def play_url(self, url: str) -> None:
        self.observer = PLAYBACK_OBSERVER.get()
        assert self.observer is not None, "observer must be set in the play task's context"
        try:
            if self.foreign_playing:
                self.observer.on_now_playing("com.google.ios.youtube", "Playing")
            if self.fail is not None:
                raise self.fail
            await self.observer.before_play()
            if self.confirm_early:
                self.report_playing()
            self.observer.on_rate_control(self.set_rate)
            self.observer.on_playing()
            if self.confirm:
                self.report_playing()
            await self.finish
        except asyncio.CancelledError:
            self.cancelled = True
            raise


class FakeAtv:
    def __init__(self, stream: FakeStream) -> None:
        self.stream = stream
        self.closes = 0

    def close(self) -> set:
        self.closes += 1
        return set()


class FakeSun:
    """Sunrise 07:00, sunset 19:00; golden hour 06:30–07:30 and 18:30–19:30 local, every day."""

    def __init__(self, tz) -> None:
        self.tz = tz

    def _at(self, day, hh, mm=0):
        from datetime import time

        return datetime.combine(day, time(hh, mm), tzinfo=self.tz)

    def sunrise(self, day):
        return self._at(day, 7)

    def sunset(self, day):
        return self._at(day, 19)

    def golden_hour(self, day, rising):
        return (self._at(day, 6, 30), self._at(day, 7, 30)) if rising else (self._at(day, 18, 30), self._at(day, 19, 30))


class FakeSettings:
    """A mutable settings provider: tests replace `.value` to simulate a UI save."""

    def __init__(self, value) -> None:
        self.value = value

    def __call__(self):
        return self.value

    def change(self, **changes) -> None:
        from dataclasses import replace

        self.value = replace(self.value, **changes)


# ---- pyatv at the receiver-setup boundary: scan and pair ---------------------------------


class FakeAirPlayService:
    def __init__(self, identifier: str | None, port: int, properties: dict) -> None:
        self.identifier = identifier
        self.port = port
        self.properties = properties
        self.credentials: str | None = None


class FakeScanConfig:
    """What pyatv.scan returns for one device: name, address, device_info and an AirPlay service."""

    def __init__(self, name: str, ip: str, raw_model: str | None, identifier: str | None = "AA:BB:CC:DD:EE:01",
                 port: int = 7000, properties: dict | None = None, airplay: bool = True) -> None:
        from ipaddress import ip_address
        from types import SimpleNamespace

        self.name = name
        self.address = ip_address(ip)
        self.device_info = SimpleNamespace(raw_model=raw_model)
        props = {"model": raw_model or "", "deviceid": identifier or "", **(properties or {})}
        self._service = FakeAirPlayService(identifier, port, props) if airplay else None

    def get_service(self, protocol):
        return self._service


class FakePairingHandler:
    """pyatv's PairingHandler: `script` decides each finish (a credentials string or an exception)."""

    def __init__(self, owner: "FakePyatv", config, name: str | None, protocol=None) -> None:
        self._owner = owner
        self.config = config
        self.name = name
        self.protocol = protocol
        self.service = FakeAirPlayService(None, 7000, {})
        self.pin_code: str | None = None
        self.begun = 0
        self.closed = False
        self.env_name_at_begin: str | None = None

    async def begin(self) -> None:
        self.begun += 1
        self._owner.begins += 1
        self.env_name_at_begin = self._owner.environ.get("AIRPLAY_CLIENT_NAME")
        if self._owner.begin_error is not None:
            raise self._owner.begin_error

    def pin(self, pin) -> None:
        self.pin_code = str(pin).zfill(4)

    async def finish(self) -> None:
        outcome = self._owner.finish_script.pop(0) if self._owner.finish_script else None
        if isinstance(outcome, BaseException):
            raise outcome
        if outcome is None:
            from pyatv import exceptions as pyatv_exc

            if self.pin_code != self._owner.pin:
                raise pyatv_exc.PairingError("pair-setup failed: M4 proof mismatch")
            outcome = self._owner.credentials
        self.service.credentials = outcome

    async def close(self) -> None:
        self.closed = True


class FakePyatv:
    """Injected in place of pyatv.scan / pyatv.pair. Multicast scans return `devices`; a unicast
    scan (hosts=[ip]) returns the device at that address. Pairing accepts `pin`."""

    def __init__(self, devices: list | None = None, pin: str = "1234",
                 credentials: str = "FAKE-CREDS", environ: dict | None = None,
                 unicast_blind: bool = False) -> None:
        self.devices = list(devices or [])
        self.unicast_blind = unicast_blind  # off-subnet devices: only multicast (a reflector) finds them
        self.unicast_devices: list | None = None  # what unicast answers, where that differs from multicast
        self.pin = pin
        self.credentials = credentials
        self.environ = {} if environ is None else environ
        self.finish_script: list = []
        self.begin_error: BaseException | None = None
        self.scans: list[dict] = []
        self.handlers: list[FakePairingHandler] = []
        self.begins = 0
        # connect: each call pops the next scripted outcome (None = a FakeAppleTv, an exception = raise)
        self.connect_script: list = []
        self.connects: list[dict] = []
        self.links: list["FakeAppleTv"] = []
        self.playing = FakePlaying()
        self.app: tuple[str, str] | None = ("com.apple.TVWatchList", "TV")
        self.app_list: list[tuple[str, str]] = [("com.apple.TVWatchList", "TV"), ("com.netflix.Netflix", "Netflix")]
        self.artwork_bytes: bytes | None = None
        self.artwork_calls = 0
        self.artwork_error: BaseException | None = None
        self.poll_error: BaseException | None = None
        self.app_list_calls = 0

    async def scan(self, loop, timeout=5, hosts=None, protocol=None, identifier=None, **kw):
        self.scans.append({"hosts": hosts, "timeout": timeout, "protocol": protocol, "identifier": identifier})
        unicast = self.devices if self.unicast_devices is None else self.unicast_devices
        found = list(self.devices) if hosts is None else [d for d in unicast if str(d.address) in hosts]
        if hosts is not None and self.unicast_blind:
            found = []
        if identifier is not None:
            wanted = {identifier} if isinstance(identifier, str) else set(identifier)
            found = [d for d in found if wanted & set(getattr(d, "all_identifiers", ()))]
        # pyatv stops a multicast scan for an identifier at the first matching answer, so the record
        # may lack services: seen in the field as audio streaming (RAOP) only
        if hosts is None and identifier is not None:
            found = [d.with_services("raop") if hasattr(d, "with_services") else d for d in found]
        # pyatv returns fresh config objects on every scan, so credentials never leak between connects
        return [d.clone() if hasattr(d, "clone") else d for d in found]

    async def connect(self, config, loop, **kwargs):
        self.connects.append({"config": config, "credentials": dict(getattr(config, "credentials", {})),
                              "env": dict(self.environ)})
        outcome = self.connect_script.pop(0) if self.connect_script else None
        if isinstance(outcome, BaseException):
            raise outcome
        atv = FakeAppleTv(self, config)
        self.links.append(atv)
        return atv

    @property
    def link(self) -> "FakeAppleTv":
        return self.links[-1]

    async def pair(self, config, protocol, loop, **kwargs):
        handler = FakePairingHandler(self, config, kwargs.get("name"), protocol)
        self.handlers.append(handler)
        return handler


# ---- pyatv at the Apple TV boundary: an Apple TV's scan record and its connection ------------


class FakeService:
    def __init__(self, protocol, identifier: str) -> None:
        self.protocol = protocol
        self.identifier = identifier
        self.port = 7000
        self.properties: dict = {}
        self.credentials: str | None = None


class FakeAtvConfig:
    """What pyatv.scan returns for an Apple TV: tvOS device info and its AirPlay, Companion and RAOP
    services. `services` narrows them to a partial record. With `tunnel`, connecting over AirPlay sets up
    the MRP remote control tunnel that metadata comes from."""

    def __init__(self, name: str, ip: str, identifier: str = "ATV-ID-1", os: str = "tvos",
                 model: str = "Apple TV 4K (gen 2)", companion: bool = True,
                 services: tuple[str, ...] | None = None, tunnel: bool = True) -> None:
        from ipaddress import ip_address
        from types import SimpleNamespace

        from pyatv.const import OperatingSystem, Protocol

        self._args = (name, ip, identifier, os, model, companion)
        self.tunnel = tunnel
        self.name = name
        self.address = ip_address(ip)
        self.identifier = identifier
        self.all_identifiers = [identifier, f"{identifier}-MRP"]
        system = {"tvos": OperatingSystem.TvOS, "macos": OperatingSystem.MacOS,
                  "audioos": OperatingSystem.Unknown}[os]
        self.device_info = SimpleNamespace(operating_system=system, model_str=model, raw_model="AppleTV11,1")
        names = services if services is not None else ("airplay", "raop", *(("companion",) if companion else ()))
        by_name = {"airplay": Protocol.AirPlay, "companion": Protocol.Companion, "raop": Protocol.RAOP}
        protocols = [by_name[n] for n in names]
        self._names = names
        self._services = {p: FakeService(p, identifier) for p in protocols}
        self.credentials: dict = {}

    def clone(self) -> "FakeAtvConfig":
        return FakeAtvConfig(*self._args, services=self._names, tunnel=self.tunnel)

    def with_services(self, *names: str, tunnel: bool | None = None) -> "FakeAtvConfig":
        return FakeAtvConfig(*self._args, services=names, tunnel=self.tunnel if tunnel is None else tunnel)

    @property
    def services(self):
        return list(self._services.values())

    def get_service(self, protocol):
        return self._services.get(protocol)

    def set_credentials(self, protocol, credentials: str) -> bool:
        service = self._services.get(protocol)
        if service is None:
            return False
        service.credentials = credentials
        self.credentials[protocol] = credentials
        return True


class FakePlaying:
    """pyatv's Playing: what the Apple TV reports."""

    def __init__(self, state: str = "Idle", title=None, artist=None, album=None, series=None, season=None,
                 episode=None, position=None, total_time=None, hash: str | None = None,
                 media_type: str = "Unknown") -> None:
        from pyatv.const import DeviceState, MediaType

        self.device_state = getattr(DeviceState, state)
        self.media_type = getattr(MediaType, media_type)
        self.title, self.artist, self.album = title, artist, album
        self.series_name, self.season_number, self.episode_number = series, season, episode
        self.position, self.total_time = position, total_time
        self.hash = hash


class _FakePushUpdater(StateProducer):
    def __init__(self) -> None:
        super().__init__()  # pyatv holds its listener by weak reference only
        self.started = 0
        self.stopped = 0

    def start(self, initial_delay: int = 0) -> None:
        self.started += 1

    def stop(self) -> None:
        self.stopped += 1


class _FakeMetadata:
    """pyatv's metadata facade. Without the MRP tunnel, RAOP serves it and always reads idle."""

    def __init__(self, owner: FakePyatv, config) -> None:
        from pyatv.const import Protocol

        self._owner = owner
        offered = {s.protocol for s in getattr(config, "services", ())}
        if Protocol.AirPlay in offered and config.tunnel:
            self.main_protocol = Protocol.MRP
        else:
            self.main_protocol = Protocol.RAOP if Protocol.RAOP in offered else None

    async def playing(self):
        from pyatv.const import Protocol

        if self.main_protocol != Protocol.MRP:
            return FakePlaying()
        if self._owner.poll_error is not None:
            raise self._owner.poll_error
        return self._owner.playing

    @property
    def app(self):
        from types import SimpleNamespace

        app = self._owner.app
        return None if app is None else SimpleNamespace(identifier=app[0], name=app[1])

    @property
    def artwork_id(self) -> str:
        return self._owner.playing.hash or ""

    async def artwork(self, width=512, height=None):
        from types import SimpleNamespace

        self._owner.artwork_calls += 1
        if self._owner.artwork_error is not None:
            raise self._owner.artwork_error
        data = self._owner.artwork_bytes
        return None if data is None else SimpleNamespace(bytes=data, mimetype="image/png", width=width, height=width)


class _FakeApps:
    def __init__(self, owner: FakePyatv) -> None:
        self._owner = owner

    async def app_list(self):
        from types import SimpleNamespace

        self._owner.app_list_calls += 1
        return [SimpleNamespace(identifier=i, name=n) for i, n in self._owner.app_list]


class FakeAppleTv(StateProducer):
    """pyatv's AppleTV for one connect: push_updater, metadata, apps, listener and close()."""

    def __init__(self, owner: FakePyatv, config) -> None:
        super().__init__()  # as in pyatv, the listener is held by weak reference only
        self.config = config
        self.push_updater = _FakePushUpdater()
        self.metadata = _FakeMetadata(owner, config)
        self.apps = _FakeApps(owner)
        self.closed = False
        self._owner = owner

    def close(self) -> set:
        self.closed = True
        if self.listener is not None:
            self.listener.connection_closed()
        return set()

    # test helpers
    def push(self, playing: FakePlaying | None = None) -> None:
        if playing is not None:
            self._owner.playing = playing
        self.push_updater.listener.playstatus_update(self.push_updater, self._owner.playing)

    def lose(self, exc: Exception | None = None) -> None:
        self.listener.connection_lost(exc or ConnectionResetError("reset"))


# ---- seamless switching: per-source remuxers and the splicer ---------------------------------


class FakeSourceRemuxer:
    """One source pipeline. `outcome`: None starts at once, an exception raises, "hang" waits for
    release() (or release(exc) to fail)."""

    def __init__(self, out_dir: Path, outcome=None) -> None:
        self.out_dir = out_dir
        self.outcome = outcome
        self.params: list = []
        self.running = False
        self.stops = 0
        self.failed: asyncio.Future = asyncio.get_running_loop().create_future()
        self._gate: asyncio.Future = asyncio.get_running_loop().create_future()

    async def start(self, params) -> str:
        self.params.append(params)
        self.running = True
        if self.outcome == "hang":
            await self._gate
        elif self.outcome is not None:
            self.running = False
            raise self.outcome
        return "http://192.0.2.10:8765/index.m3u8"

    def release(self, exc: BaseException | None = None) -> None:
        if self._gate.done():  # cancelled with its start: too late to matter
            return
        if exc is None:
            self._gate.set_result(None)
        else:
            self.running = False
            self._gate.set_exception(exc)

    def fail(self, reason: str) -> None:
        self.failed.set_result(reason)

    async def stop(self) -> None:
        self.stops += 1
        self.running = False
        if not self.failed.done():
            self.failed.cancel()


class FakeRemuxerFactory:
    """source_remuxers for the runner: each call makes a FakeSourceRemuxer with the next scripted
    outcome (default: start at once)."""

    def __init__(self, outcomes: list | None = None) -> None:
        self.outcomes = list(outcomes or [])
        self.instances: list[FakeSourceRemuxer] = []

    def __call__(self, out_dir: Path) -> FakeSourceRemuxer:
        rmx = FakeSourceRemuxer(out_dir, self.outcomes.pop(0) if self.outcomes else None)
        self.instances.append(rmx)
        return rmx

    @property
    def dirs(self) -> list[Path]:
        return [r.out_dir for r in self.instances]

    @property
    def running(self) -> list[FakeSourceRemuxer]:
        return [r for r in self.instances if r.running]

    @property
    def last(self) -> FakeSourceRemuxer:
        return self.instances[-1]


class FakeSplicer:
    """Records open / cut / close; `fail_cuts` makes the next cuts raise."""

    def __init__(self, root: Path = Path("/hls")) -> None:
        self.root = root
        self.events: list[tuple] = []
        self.fail_cuts = 0
        self.is_open = False
        self.sessions = 0

    def source_dir(self, src_id: int) -> Path:
        return self.root / f"src-{src_id}"

    def url(self) -> str:
        return f"http://192.0.2.10:8765/session-{self.sessions}/index.m3u8"

    def open(self) -> None:
        self.is_open = True
        self.sessions += 1
        self.events.append(("open",))

    def cut_to(self, src_id: int, src_dir: Path) -> None:
        if self.fail_cuts:
            self.fail_cuts -= 1
            raise OSError("cannot link")
        self.events.append(("cut", src_id))

    async def close(self) -> None:
        self.is_open = False
        self.events.append(("close",))

    @property
    def cuts(self) -> list[int]:
        return [e[1] for e in self.events if e[0] == "cut"]


DEADLOCK_GUARD_S = 5.0  # only bounds a broken test; a passing run never waits this long


class SignallingLock:
    """A threading.Lock that sets `contended` when a caller finds it held and has to wait. Lets a test release a
    blocked holder once a second thread has either finished (no locking) or queued on the lock (locking)."""

    def __init__(self, contended: threading.Event) -> None:
        self._lock = threading.Lock()
        self._contended = contended

    def __enter__(self) -> None:
        if not self._lock.acquire(blocking=False):
            self._contended.set()
            self._lock.acquire()

    def __exit__(self, *exc: object) -> None:
        self._lock.release()


def race(first: Callable[[], object], second: Callable[[], object], first_inside: threading.Event,
         release_first: threading.Event, progress: threading.Event) -> None:
    """Run `first` on a thread until it blocks inside (it sets `first_inside`, then waits on `release_first`), run
    `second` on another thread until it finishes or queues on the lock (`progress`), then release `first`."""

    def run_second() -> None:
        second()
        progress.set()

    a = threading.Thread(target=first, name="A")
    a.start()
    assert first_inside.wait(DEADLOCK_GUARD_S)
    b = threading.Thread(target=run_second, name="B")
    b.start()
    assert progress.wait(DEADLOCK_GUARD_S)
    release_first.set()
    a.join(DEADLOCK_GUARD_S)
    b.join(DEADLOCK_GUARD_S)
    assert not a.is_alive() and not b.is_alive()
