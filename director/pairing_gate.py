"""The director's one pairing session, shared by every flow that pairs with pyatv.

Only one pairing runs at a time, whether for the receiver (the setup wizard) or an Apple TV,
so a receiver session makes Apple TV pairing `busy` and the reverse. A lease's id is random
and compared in constant time. Its deadline counts from the owner's last successful step
(`touch`) on the injected clock. When it passes, the gate calls the owner's `on_expire`, which
takes the owner's own lock and then asks `expire(lease)` whether the lease really lapsed: a
step that renewed it while the callback waited for that lock keeps it alive.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from director.clock import Clock

_LOGGER = logging.getLogger(__name__)

SESSION_TTL_S = 120


class GateError(Exception):
    """code: busy | expired | no_session."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Lease:
    id: str
    owner: str

    def __repr__(self) -> str:
        return f"Lease(owner={self.owner!r})"  # the id is a bearer token: never in logs


OnExpire = Callable[[Lease], Awaitable[None]]


class PairingGate:
    def __init__(self, clock: Clock, ttl_s: float = SESSION_TTL_S,
                 token: Callable[[], str] = lambda: secrets.token_urlsafe(16)) -> None:
        self._clock = clock
        self._ttl_s = ttl_s
        self._token = token
        self._lease: Lease | None = None
        self._on_expire: OnExpire | None = None
        self._deadline: float | None = None
        self._task: asyncio.Task | None = None
        self._expired: str | None = None

    @property
    def holder(self) -> Lease | None:
        return self._lease

    def acquire(self, owner: str, on_expire: OnExpire) -> Lease:
        """A new lease for `owner`, or `busy` while anyone holds one. No deadline until the first touch."""
        if self._lease is not None:
            raise GateError("busy")
        lease = Lease(self._token(), owner)
        self._lease, self._on_expire, self._deadline, self._expired = lease, on_expire, None, None
        return lease

    def get(self, session_id: str, owner: str) -> Lease:
        lease = self._lease
        if lease is not None and _same(lease.id, session_id):
            if lease.owner != owner:
                raise GateError("busy")
            return lease
        if self._expired is not None and _same(self._expired, session_id):
            raise GateError("expired")
        raise GateError("no_session")

    def touch(self, lease: Lease, ttl_s: float | None = None) -> None:
        """Renew the deadline from now (a successful step)."""
        if self._lease is not lease:
            return
        self._deadline = self._clock.monotonic() + (self._ttl_s if ttl_s is None else ttl_s)
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._expire_when_due(lease))

    def expire(self, lease: Lease) -> bool:
        """Called from on_expire under the owner's lock: True (and the lease is gone, its id
        remembered as expired) only when `lease` is still held and its deadline has passed."""
        if self._lease is not lease or self._deadline is None or self._deadline > self._clock.monotonic():
            return False
        _LOGGER.info("pairing session expired")
        self._drop()
        self._expired = lease.id
        return True

    def release(self, lease: Lease) -> None:
        """Idempotent. Stops the expiry timer, unless it is the caller."""
        if self._lease is lease:
            self._drop()

    async def close(self) -> None:
        """At shutdown: drop any lease and wait for the expiry timer to end."""
        task = self._task
        self._drop()
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _drop(self) -> None:
        task = self._task
        self._lease = self._on_expire = self._deadline = self._task = None
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    async def _expire_when_due(self, lease: Lease) -> None:
        while self._lease is lease and self._deadline is not None:
            wait = self._deadline - self._clock.monotonic()
            if wait > 0:
                await self._clock.sleep(wait)
                continue
            on_expire = self._on_expire
            if on_expire is None:
                return
            await on_expire(lease)
            if self._lease is lease and self._deadline is not None and self._deadline <= self._clock.monotonic():
                return  # the owner declined to expire it without renewing: stop rather than spin


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
