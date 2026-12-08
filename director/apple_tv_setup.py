"""Add Apple TV: find it, then Code 1 (AirPlay, what's playing), then Code 2 (Companion, the app list).

A session is a lease on the director's one pairing gate, shared with the receiver wizard, so
either flow is `busy` while the other pairs. Codes are held in memory and nothing is written
until the last code: `finish` on the last required code, or `skip` after Code 1, commits.
Three modes:
- add: a discovered Apple TV, Code 1 then Code 2 (or skip, or a device without Companion);
- repair: a library device by id, the same two codes; the new codes replace the old ones only
  at commit (a skipped Code 2 keeps the old app-list pairing), so Cancel leaves it as it was;
- companion: "Pair app list", Code 2 alone for a library device, merged with its AirPlay pairing.
Commit saves the device and its credentials, then `service.reconcile` restarts its link. The
runner is never suspended: pairing an Apple TV doesn't touch the receiver.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, replace
from typing import Any, Literal, Protocol

from director.apple_tv_pyatv import FoundAppleTv, LinkError
from director.apple_tv_store import MAX_DEVICES, AppleTv, AppleTvCreds, Library, TooMany
from director.config import Credentials
from director.pairing_gate import GateError, Lease, PairingGate
from director.pyatv_pairing import PIN_PATTERN, PairingFailed, PairingHandle
from director.rules import slugify

_LOGGER = logging.getLogger(__name__)

GATE_OWNER = "apple_tv"
PROTOCOL_NAMES = ("airplay", "companion")
NAME_MAX = 120

Mode = Literal["add", "repair", "companion"]


class AppleTvSetupError(Exception):
    """A step Add Apple TV cannot take; `code` is what the API returns."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class BoundaryLike(Protocol):
    async def discover(self) -> list[FoundAppleTv]: ...

    async def scan_ip(self, ip: str) -> FoundAppleTv | None: ...

    async def open_pairing(self, address: str, identifiers: Any, protocol: Any) -> PairingHandle: ...


class StoreLike(Protocol):
    @property
    def library(self) -> Library: ...

    def creds(self, device_id: str) -> AppleTvCreds | None: ...

    def save_device(self, device: AppleTv, creds: AppleTvCreds) -> Library: ...


class ServiceLike(Protocol):
    def reconcile(self, restart: frozenset[str] = frozenset()) -> None: ...


@dataclass(frozen=True)
class _Target:
    name: str
    model: str | None
    address: str
    identifiers: tuple[str, ...]
    companion: bool  # offers Companion (a library device: assumed, its rescan decides)
    library_id: str | None  # None while adding

    def is_(self, device: str) -> bool:
        return device == self.library_id or device in self.identifiers


@dataclass
class _Session:
    lease: Lease
    target: _Target
    mode: Mode
    protocol: str
    handle: PairingHandle
    airplay: Credentials | None = None
    companion: Credentials | None = None


def _protocol(name: str) -> Any:
    from pyatv.const import Protocol as PyatvProtocol

    return PyatvProtocol.AirPlay if name == "airplay" else PyatvProtocol.Companion


class AppleTvSetup:
    def __init__(self, gate: PairingGate, boundary: BoundaryLike, store: StoreLike, service: ServiceLike) -> None:
        self._gate = gate
        self._boundary = boundary
        self._store = store
        self._service = service
        self._lock = asyncio.Lock()
        self._session: _Session | None = None
        self._known: dict[str, FoundAppleTv] = {}

    @property
    def active(self) -> bool:
        return self._session is not None

    # ---- find ---------------------------------------------------------------------------------

    async def discover(self) -> list[FoundAppleTv]:
        return self._remember(await self._boundary.discover())

    async def scan(self, ip: str) -> FoundAppleTv | None:
        found = await self._boundary.scan_ip(ip)
        return None if found is None else self._remember([found])[0]

    def _remember(self, found: list[FoundAppleTv]) -> list[FoundAppleTv]:
        self._known.update({f.id: f for f in found})
        return [replace(f, added=self._library_match(f.identifiers) is not None) for f in found]

    def _library_match(self, identifiers: tuple[str, ...]) -> AppleTv | None:
        ids = set(identifiers)
        return next((d for d in self._store.library.devices if ids & set(d.identifiers)), None)

    # ---- pair ---------------------------------------------------------------------------------

    async def start_pair(self, device: str, protocol: str, session_id: str | None = None) -> str:
        """Show a code on the Apple TV. With the active session's id: a new code, or Code 2 after Code 1."""
        if protocol not in PROTOCOL_NAMES:
            raise AppleTvSetupError("bad_protocol")
        async with self._lock:
            if session_id is not None:
                return await self._next_code(self._get(session_id), device, protocol)
            target, mode = self._target(device, protocol)
            try:
                lease = self._gate.acquire(GATE_OWNER, self._on_expire)
            except GateError as exc:
                raise AppleTvSetupError(exc.code) from None
            try:
                handle = await self._open(target, protocol)
            except BaseException:
                self._gate.release(lease)
                raise
            self._session = _Session(lease, target, mode, protocol, handle)
            self._gate.touch(lease)
            _LOGGER.info("pairing %s with Apple TV %s started", protocol, target.address)
            return lease.id

    def _target(self, device: str, protocol: str) -> tuple[_Target, Mode]:
        library = self._store.library
        saved = library.get(device)
        if saved is None:
            found = self._known.get(device)
            if found is None:
                raise AppleTvSetupError("not_found")
            saved = self._library_match(found.identifiers)
            if saved is None:
                if protocol != "airplay":
                    raise AppleTvSetupError("not_paired")
                if len(library.devices) >= MAX_DEVICES:
                    raise AppleTvSetupError("too_many")
                return _Target(found.name[:NAME_MAX], found.model, found.ip, found.identifiers, found.companion,
                               None), "add"
        if protocol == "companion" and self._store.creds(saved.id) is None:
            raise AppleTvSetupError("not_paired")  # its AirPlay pairing is gone: re-pair from Code 1
        target = _Target(saved.name, saved.model, saved.address, saved.identifiers, True, saved.id)
        return target, "repair" if protocol == "airplay" else "companion"

    async def _open(self, target: _Target, protocol: str) -> PairingHandle:
        try:
            handle = await self._boundary.open_pairing(target.address, target.identifiers, _protocol(protocol))
        except LinkError as exc:
            raise AppleTvSetupError(exc.kind) from None
        try:
            await handle.begin()
        except PairingFailed as exc:
            await handle.close()
            raise AppleTvSetupError(exc.kind) from None
        return handle

    async def _next_code(self, session: _Session, device: str, protocol: str) -> str:
        if not session.target.is_(device):
            raise AppleTvSetupError("busy")  # another device mid-session: Cancel first
        if protocol == session.protocol:
            try:
                await session.handle.begin()  # "Show a new code"
            except PairingFailed as exc:
                raise AppleTvSetupError(exc.kind) from None
        elif protocol == "companion" and session.airplay is not None and session.target.companion:
            await session.handle.close()
            session.handle = await self._open(session.target, "companion")
            session.protocol = "companion"
        else:
            raise AppleTvSetupError("wrong_step")
        self._gate.touch(session.lease)
        return session.lease.id

    async def finish(self, session_id: str, pin: str) -> dict[str, Any]:
        async with self._lock:
            session = self._get(session_id)
            if not PIN_PATTERN.fullmatch(pin):
                raise AppleTvSetupError("bad_pin")
            try:
                credentials = await session.handle.finish(pin)
            except ValueError:
                raise AppleTvSetupError("bad_pin") from None
            except PairingFailed as exc:
                raise AppleTvSetupError(exc.kind) from None
            await session.handle.close()
            if session.protocol == "airplay":
                session.airplay = credentials
            else:
                session.companion = credentials
            _LOGGER.info("Apple TV %s accepted the %s code", session.target.address, session.protocol)
            if session.protocol == "airplay" and session.target.companion:
                self._gate.touch(session.lease)
                return {"done": False, "next": "companion", "device_id": None}
            return await self._commit(session)

    async def skip(self, session_id: str) -> dict[str, Any]:
        """Save with AirPlay only (Code 2 skipped: any app will count)."""
        async with self._lock:
            session = self._get(session_id)
            if session.airplay is None or session.mode == "companion":
                raise AppleTvSetupError("wrong_step")
            return await self._commit(session)

    async def _commit(self, session: _Session) -> dict[str, Any]:
        try:
            device, creds = self._record(session)
        except AppleTvSetupError:
            await self._end(session)  # removed mid-session: nothing to save, free the gate
            raise
        try:
            self._store.save_device(device, creds)
        except TooMany:
            await self._end(session)
            raise AppleTvSetupError("too_many") from None
        except Exception as exc:  # noqa: BLE001 - any failed save frees the gate; never a bare 500
            _LOGGER.error("could not save the Apple TV (%s)", type(exc).__name__)
            await self._end(session)
            raise AppleTvSetupError("save_failed") from None
        await self._end(session)
        self._service.reconcile(restart=frozenset({device.id}))
        _LOGGER.info("Apple TV %s saved", device.id)
        return {"done": True, "next": None, "device_id": device.id}

    def _record(self, session: _Session) -> tuple[AppleTv, AppleTvCreds]:
        target = session.target
        if target.library_id is None:
            assert session.airplay is not None
            device_id = slugify(target.name, self._store.library.ids, fallback="apple-tv")
            device = AppleTv(id=device_id, name=target.name, model=target.model, identifiers=target.identifiers,
                             address=target.address,
                             paired={"airplay": True, "companion": session.companion is not None})
            return device, AppleTvCreds(session.airplay, session.companion)
        saved = self._store.library.get(target.library_id)
        old = self._store.creds(target.library_id)
        if saved is None:
            raise AppleTvSetupError("not_found")
        airplay = session.airplay or (old.airplay if old is not None else None)
        if airplay is None:
            raise AppleTvSetupError("not_paired")
        companion = session.companion or (old.companion if old is not None and saved.paired.companion else None)
        device = saved.model_copy(update={"paired": saved.paired.model_copy(
            update={"airplay": True, "companion": companion is not None})})
        return device, AppleTvCreds(airplay, companion)

    # ---- every other way out ------------------------------------------------------------------

    async def cancel(self) -> None:
        """Drop the session and its pending codes; saved pairings stay as they were. Idempotent."""
        async with self._lock:
            session = self._session
            if session is not None:
                await self._end(session)

    async def close(self) -> None:
        await self.cancel()

    def _get(self, session_id: str) -> _Session:
        try:
            lease = self._gate.get(session_id, GATE_OWNER)
        except GateError as exc:
            raise AppleTvSetupError(exc.code) from None
        session = self._session
        if session is None or session.lease is not lease:
            raise AppleTvSetupError("no_session")
        return session

    async def _on_expire(self, lease: Lease) -> None:
        async with self._lock:
            session = self._session
            if session is None or session.lease is not lease or not self._gate.expire(lease):
                return
            _LOGGER.info("Apple TV pairing session expired")
            await self._end(session)

    async def _end(self, session: _Session) -> None:
        if self._session is session:
            self._session = None
        self._gate.release(session.lease)
        await session.handle.close()
