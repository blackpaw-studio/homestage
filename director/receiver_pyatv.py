"""The setup wizard's pyatv boundary: find AirPlay receivers and pair with the PIN the TV shows.

pyatv's `scan` and `pair` are injected so tests fake them. pyatv errors become
`PairingFailed(kind)` carrying only a code, never pyatv's message text. All of this runs
while the runner is suspended (plan risk 1): the client name travels through the
process-global AIRPLAY_CLIENT_NAME, which nothing else may touch meanwhile.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from typing import Any

from director.config import AirPlayServiceConfig, DeviceConfig, validate_client_name
from director.pyatv_pairing import PairingFailed, PairingHandle  # noqa: F401 - re-exported for the wizard
from director.sender import CLIENT_NAME_ENV, manual_device_config

_LOGGER = logging.getLogger(__name__)

DISCOVER_TIMEOUT_S = 4
HOMEVIEW_MODEL_PREFIX = "HomeAccessory"

ScanFn = Callable[..., Awaitable[list[Any]]]
PairFn = Callable[..., Awaitable[Any]]
InfoFn = Callable[[str], Awaitable["Found | None"]]


@dataclass(frozen=True)
class Found:
    name: str
    model: str | None
    ip: str
    airplay_service: AirPlayServiceConfig

    @property
    def homeview(self) -> bool:
        return (self.model or "").startswith(HOMEVIEW_MODEL_PREFIX)

    def device(self, client_name: str) -> DeviceConfig:
        return DeviceConfig(ip=self.ip, identifier=self.airplay_service.identifier,
                            airplay_service=self.airplay_service, client_name=client_name)


def _airplay_protocol() -> Any:
    from pyatv.const import Protocol

    return Protocol.AirPlay


def _found(config: Any) -> Found | None:
    service = config.get_service(_airplay_protocol())
    if service is None or not service.identifier:
        return None
    properties = {str(k): str(v) for k, v in (service.properties or {}).items()}
    model = getattr(config.device_info, "raw_model", None) or properties.get("model") or None
    try:
        record = AirPlayServiceConfig(identifier=service.identifier, port=service.port, name=str(config.name),
                                      properties=properties)
    except ValueError:
        _LOGGER.info("skipping an AirPlay device with an unusable service record")
        return None
    return Found(str(config.name), model, str(config.address), record)


def _ordered(found: list[Found]) -> list[Found]:
    return sorted(found, key=lambda f: (not f.homeview, f.name.lower(), f.ip))


class PyatvReceivers:
    def __init__(self, scan: ScanFn | None = None, pair: PairFn | None = None,
                 environ: MutableMapping[str, str] | None = None, timeout: int = DISCOVER_TIMEOUT_S,
                 info: InfoFn | None = None) -> None:
        self._scan = scan
        self._info = info
        self._pair = pair
        self._environ = os.environ if environ is None else environ
        self._timeout = timeout

    async def _scan_fn(self, **kwargs: Any) -> list[Any]:
        import pyatv

        loop = asyncio.get_running_loop()
        return await (self._scan or pyatv.scan)(loop, timeout=self._timeout, protocol=_airplay_protocol(), **kwargs)

    async def discover(self) -> list[Found]:
        """AirPlay receivers that answer mDNS on this network, HomeView models first."""
        configs = await self._scan_fn()
        return _ordered([f for f in map(_found, configs) if f is not None])

    async def scan_ip(self, ip: str) -> Found | None:
        """The AirPlay receiver at one address (unicast mDNS, then its /info across subnets), or None."""
        configs = await self._scan_fn(hosts=[ip])
        found = [f for f in map(_found, configs) if f is not None and f.ip == ip]
        if found:
            return found[0]
        return None if self._info is None else await self._info(ip)

    async def open_pairing(self, found: Found, client_name: str) -> PairingHandle:
        import pyatv

        name = validate_client_name(client_name)
        pair = self._pair or pyatv.pair

        async def open_handler() -> Any:
            # The patched pyatv reads the pairing name from here in pair-setup (hap.py).
            self._environ[CLIENT_NAME_ENV] = name
            config = manual_device_config(found.device(name))
            return await pair(config, _airplay_protocol(), asyncio.get_running_loop(), name=name)

        return PairingHandle(open_handler)
