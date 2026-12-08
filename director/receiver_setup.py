"""The setup wizard's controller: one pairing session, from the PIN to a committed receiver.

A session goes pairing -> paired -> tested -> committed. Starting one suspends the runner,
so the wizard has sole use of pyatv and the remuxer. `test` applies the
candidate receiver to the slot live and plays the test card; `commit` saves it and resumes
the rules. Every other way out (cancel, abort, expiry, a failed test or save, any unexpected
error) goes through one idempotent `_restore`: the previous receiver goes back in the slot
and the runner returns to where it was.
The one exception: if the previous receiver cannot be put back (its address is gone), the slot
is emptied and the runner halts with RESTORE_FAILED, so the untested candidate never plays.

Every step runs under one lock. The session is a lease on the director's one pairing gate
(director.pairing_gate), shared with Add Apple TV, so either flow is `busy` while the other pairs.
The 2-minute expiry (10 minutes once the test card has played) counts from the last successful
step on the injected clock; session ids are random and compared in constant time.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from director.card.test_card import TEST_CARD_ID
from director.clock import Clock
from director.config import Credentials, lan_bind_ip, validate_client_name
from director.interfaces import Address, preselect
from director.pairing_gate import GateError, Lease, PairingGate
from director.receiver_pyatv import Found, PairingFailed, PairingHandle
from director.receiver_runtime import ReceiverRuntime, ReceiverSlot, SlotSender
from director.receiver_store import ReceiverRecord
from director.remuxer import CardParams
from director.sender import CredentialsRejected, ReceiverBusy

_LOGGER = logging.getLogger(__name__)

TEST_CARD_S = 15
SESSION_TTL_S = 120
GATE_OWNER = "receiver"
# Once the test card has played, the user may be reading troubleshooting tips at the TV.
TESTED_TTL_S = 600
# The halt reason when the old receiver could not be put back (its address is gone, say).
RESTORE_FAILED = "receiver_restore_failed"


class SetupError(Exception):
    """A step the wizard cannot take; `code` is what the API returns."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class RunnerLike(Protocol):
    async def suspend_receiver(self) -> None: ...

    async def resume_receiver(self, reconfigured: bool, lost: str | None = None) -> None: ...


class ReceiversLike(Protocol):
    async def discover(self) -> list[Found]: ...

    async def scan_ip(self, ip: str) -> Found | None: ...

    async def open_pairing(self, found: Found, client_name: str) -> PairingHandle: ...


class RemuxerLike(Protocol):
    async def start(self, params: Any) -> str: ...

    async def stop(self) -> None: ...


SaveFn = Callable[[ReceiverRecord, Credentials], None]


@dataclass
class _Session:
    lease: Lease
    found: Found
    client_name: str
    handle: PairingHandle
    previous: ReceiverRuntime | None
    credentials: Credentials | None = None
    bind_ip: str | None = None
    tested: bool = False
    applied: bool = False
    playback: list[Any] = field(default_factory=list)  # the test card's session, while it plays
    stop_task: asyncio.Task | None = None

    @property
    def id(self) -> str:
        return self.lease.id


class ReceiverSetup:
    def __init__(self, runner: RunnerLike, slot: ReceiverSlot, receivers: ReceiversLike, save: SaveFn,
                 clock: Clock, remuxer: RemuxerLike, addresses: Callable[[], list[Address]],
                 managed: bool = False, fixed_bind_ip: str | None = None, test_card_s: float = TEST_CARD_S,
                 ttl_s: float = SESSION_TTL_S, tested_ttl_s: float = TESTED_TTL_S,
                 token: Callable[[], str] = lambda: secrets.token_urlsafe(16), gate: PairingGate | None = None) -> None:
        self._runner = runner
        self._slot = slot
        self._sender = SlotSender(slot)
        self._receivers = receivers
        self._save = save
        self._clock = clock
        self._remuxer = remuxer
        self._addresses = addresses
        self._managed = managed
        self._fixed_bind_ip = fixed_bind_ip
        self._test_card_s = test_card_s
        self._ttl_s = ttl_s
        self._tested_ttl_s = tested_ttl_s
        self._gate = PairingGate(clock, ttl_s, token) if gate is None else gate
        self._lock = asyncio.Lock()
        self._session: _Session | None = None
        self._known: dict[str, Found] = {}

    # ---- read side -------------------------------------------------------------------------

    @property
    def managed(self) -> bool:
        return self._managed

    @property
    def active(self) -> bool:
        return self._session is not None

    def committed(self) -> ReceiverRuntime | None:
        """The receiver in use outside the wizard (during a test the slot holds the candidate)."""
        return self._session.previous if self._session is not None else self._slot.current

    def network(self) -> dict[str, Any]:
        """This host's addresses for the Network step, with the one on the receiver's subnet."""
        session = self._session
        current = self.committed()
        receiver_ip = session.found.ip if session is not None else None if current is None else current.device.ip
        addresses = self._addresses()
        match = None if receiver_ip is None else preselect(addresses, receiver_ip)
        return {
            "addresses": [{"ip": a.ip, "interface": a.interface, "same_network": match is not None and a.ip == match.ip}
                          for a in addresses],
            "recommended": None if match is None else match.ip,
            "fixed": self._fixed_bind_ip,
        }

    # ---- find ---------------------------------------------------------------------------------

    async def discover(self) -> list[Found]:
        found = await self._receivers.discover()
        self._remember(found)
        return found

    async def scan(self, ip: str) -> Found | None:
        found = await self._receivers.scan_ip(ip)
        self._remember([] if found is None else [found])
        return found

    def _remember(self, found: list[Found]) -> None:
        self._known.update({f.airplay_service.identifier: f for f in found})

    # ---- pair ---------------------------------------------------------------------------------

    def _writable(self) -> None:
        if self._managed:
            raise SetupError("managed_by_config")

    def _get(self, session_id: str) -> _Session:
        try:
            lease = self._gate.get(session_id, GATE_OWNER)
        except GateError as exc:
            raise SetupError(exc.code) from None
        session = self._session
        if session is None or session.lease is not lease:
            raise SetupError("no_session")
        return session

    def _touch(self, session: _Session) -> None:
        self._gate.touch(session.lease, self._tested_ttl_s if session.tested else self._ttl_s)

    async def start_pair(self, receiver_id: str, client_name: str, session_id: str | None = None) -> str:
        """Show a PIN on the TV. With the active session's id, a fresh PIN for the same receiver
        (another receiver is `busy`: the wizard cancels before it switches)."""
        self._writable()
        async with self._lock:
            if self._session is not None:
                if session_id is None:
                    raise SetupError("busy")
                try:
                    session = self._get(session_id)
                except SetupError:
                    raise SetupError("busy") from None
                if session.found.airplay_service.identifier != receiver_id:
                    raise SetupError("busy")
                return await self._retry(session, self._client_name(client_name))
            found = self._known.get(receiver_id)
            if found is None:
                raise SetupError("not_found")
            return await self._open(found, client_name)

    @staticmethod
    def _client_name(client_name: str) -> str:
        try:
            return validate_client_name(client_name)
        except ValueError:
            raise SetupError("bad_name") from None

    async def _open(self, found: Found, client_name: str) -> str:
        client_name = self._client_name(client_name)
        try:
            lease = self._gate.acquire(GATE_OWNER, self._on_expire)
        except GateError as exc:
            raise SetupError(exc.code) from None
        previous = self._slot.current
        try:
            await self._runner.suspend_receiver()
        except BaseException:
            self._gate.release(lease)
            raise
        try:
            handle = await self._receivers.open_pairing(found, client_name)
        except BaseException:
            self._gate.release(lease)
            await self._runner.resume_receiver(False)
            raise
        session = _Session(lease, found, client_name, handle, previous)
        self._session = session
        try:
            await handle.begin()
        except PairingFailed as exc:
            await self._restore()
            raise SetupError(exc.kind) from None
        except BaseException:
            await self._restore()
            raise
        self._touch(session)
        _LOGGER.info("pairing with %s started", found.ip)
        return session.id

    async def _retry(self, session: _Session, client_name: str) -> str:
        # The runner stays suspended, so a candidate left in the slot plays nothing; `test`
        # replaces it and `_restore` takes it out. Untested, it can't be committed.
        await self._stop_playback(session)
        session.credentials, session.tested = None, False
        if client_name != session.client_name:
            # pyatv takes the pairing name when the handler opens, so an edited one needs a new handler.
            await session.handle.close()
            session.handle = await self._receivers.open_pairing(session.found, client_name)
            session.client_name = client_name
        try:
            await session.handle.begin()
        except PairingFailed as exc:
            raise SetupError(exc.kind) from None
        self._touch(session)
        return session.id

    async def finish(self, session_id: str, pin: str) -> None:
        self._writable()
        async with self._lock:
            session = self._get(session_id)
            try:
                credentials = await session.handle.finish(pin)
            except ValueError:
                raise SetupError("bad_pin") from None
            except PairingFailed as exc:
                raise SetupError(exc.kind) from None
            session.credentials = credentials
            await session.handle.close()
            self._touch(session)
            _LOGGER.info("paired with %s as %r", session.found.ip, session.client_name)

    # ---- test and commit ------------------------------------------------------------------

    def _usable_address(self, bind_ip: str) -> str:
        try:
            lan_bind_ip(bind_ip)
        except ValueError:
            raise SetupError("bad_address") from None
        allowed = {self._fixed_bind_ip} if self._fixed_bind_ip else {a.ip for a in self._addresses()}
        if bind_ip not in allowed:
            raise SetupError("bad_address")
        return bind_ip

    async def test(self, session_id: str, bind_ip: str) -> dict[str, Any]:
        """Apply the candidate receiver live and play the test card for `test_card_s`."""
        self._writable()
        async with self._lock:
            session = self._get(session_id)
            if session.credentials is None:
                raise SetupError("not_paired")
            bind_ip = self._usable_address(bind_ip)
            await self._stop_playback(session)
            session.tested = False  # until this address passes, an earlier pass on another doesn't count
            candidate = ReceiverRuntime(session.found.name, session.found.device(session.client_name),
                                        session.credentials, bind_ip)
            try:
                await self._slot.apply(candidate)
            except OSError:
                _LOGGER.warning("cannot serve video from %s", bind_ip)
                raise SetupError("bad_address") from None
            session.applied, session.bind_ip = True, bind_ip
            try:
                await self._play_test_card(session)
            except ReceiverBusy:
                await self._stop_playback(session)
                raise SetupError("receiver_busy") from None
            except Exception as exc:  # noqa: BLE001 - a failed test restores the old receiver
                kind = "credentials rejected" if isinstance(exc, CredentialsRejected) else type(exc).__name__
                _LOGGER.warning("test card did not play: %s", kind)
                await self._restore()
                raise SetupError("test_failed") from None
            session.tested = True
            self._touch(session)
            return {"seconds": self._test_card_s, "bind_ip": bind_ip}

    async def _play_test_card(self, session: _Session) -> None:
        url = await self._remuxer.start(CardParams(TEST_CARD_ID))
        try:
            playback = await self._sender.play(url)
        except BaseException:
            await self._remuxer.stop()
            raise
        session.playback.append(playback)
        session.stop_task = asyncio.create_task(self._stop_after(session, self._test_card_s))

    async def _stop_after(self, session: _Session, seconds: float) -> None:
        await self._clock.sleep(seconds)
        async with self._lock:
            if self._session is session:
                await self._stop_playback(session, from_timer=True)

    async def _stop_playback(self, session: _Session, from_timer: bool = False) -> None:
        task, session.stop_task = session.stop_task, None
        if task is not None and not from_timer and not task.done():
            task.cancel()
        playing, session.playback = session.playback, []
        for playback in playing:
            try:
                await playback.stop()
            except Exception as exc:  # noqa: BLE001 - stopping must finish
                _LOGGER.error("test card session stop failed (%s)", type(exc).__name__)  # type only: no URLs or secrets
        if playing:
            await self._remuxer.stop()

    async def commit(self, session_id: str) -> None:
        """Save the tested receiver and resume the rules with it."""
        self._writable()
        async with self._lock:
            session = self._get(session_id)
            if not session.tested or session.credentials is None or session.bind_ip is None:
                raise SetupError("not_tested")
            await self._stop_playback(session)
            found = session.found
            record = ReceiverRecord(name=found.name, ip=found.ip, airplay_service=found.airplay_service,
                                    client_name=session.client_name, bind_ip=session.bind_ip)
            try:
                self._save(record, session.credentials)
            except Exception as exc:  # noqa: BLE001 - any failed save restores; never a bare 500
                _LOGGER.error("could not save the receiver (%s)", type(exc).__name__)
                await self._restore()
                raise SetupError("save_failed") from None
            self._end(session)
            await self._runner.resume_receiver(True)
            _LOGGER.info("receiver %s set up", found.ip)

    # ---- every other way out ----------------------------------------------------------------

    async def cancel(self) -> None:
        """Cancel or abort: put back the previous receiver. Does nothing without a session."""
        self._writable()
        async with self._lock:
            await self._restore()

    abort = cancel

    async def close(self) -> None:
        """At shutdown: end any session without touching the runner (it is stopping too)."""
        async with self._lock:
            session = self._session
            if session is None:
                return
            self._end(session)
            await self._stop_playback(session)
            await session.handle.close()

    async def _on_expire(self, lease: Lease) -> None:
        async with self._lock:
            session = self._session
            # A step that renewed the lease while this waited for the lock keeps it (gate.expire says no).
            if session is None or session.lease is not lease or not self._gate.expire(lease):
                return
            _LOGGER.info("setup session expired")
            await self._restore()

    def _end(self, session: _Session) -> None:
        self._session = None
        self._gate.release(session.lease)

    async def _restore(self) -> None:
        """Idempotent: the previous receiver back in the slot, the pairing closed, the runner resumed."""
        session = self._session
        if session is None:
            return
        self._end(session)
        await self._stop_playback(session)
        lost = None
        if session.applied and not await self._put_back(session.previous):
            lost = RESTORE_FAILED
        await session.handle.close()
        await self._runner.resume_receiver(False, lost=lost)

    async def _put_back(self, previous: ReceiverRuntime | None) -> bool:
        """The previous receiver back in the slot. If that fails, empty the slot instead so the
        untested, unsaved candidate can never play; False tells the runner to halt."""
        try:
            await self._slot.apply(previous)
            return True
        except Exception as exc:  # noqa: BLE001 - keep going so the runner resumes
            _LOGGER.error("could not put the previous receiver back (%s)", type(exc).__name__)
        try:
            await self._slot.apply(None)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.error("could not clear the receiver either (%s)", type(exc).__name__)
        return False
