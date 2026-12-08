"""The receiver the director plays to, and how it is chosen at boot.

Precedence: env credentials or a YAML
`device` make the receiver *managed by the config file*; then both, plus `hls.bind_ip`,
are required and the wizard is read-only. Otherwise the wizard's data dir decides,
with a YAML `hls.bind_ip` still overriding the saved address.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol

from director.config import (
    CREDS_ENV,
    CREDS_FILE_ENV,
    Config,
    ConfigError,
    Credentials,
    DeviceConfig,
    load_credentials,
)
from director import receiver_store
from director.receiver_store import ReceiverRecord

DEFAULT_RECEIVER_NAME = "HomeView"


@dataclass(frozen=True)
class ReceiverRuntime:
    """One receiver with its credentials and the address its HLS is served from."""

    name: str
    device: DeviceConfig
    credentials: Credentials
    bind_ip: str

    @property
    def model(self) -> str | None:
        service = self.device.airplay_service
        return None if service is None else service.properties.get("model")


@dataclass(frozen=True)
class ReceiverBoot:
    managed: bool
    runtime: ReceiverRuntime | None


def runtime_from_record(record: ReceiverRecord, credentials: Credentials) -> ReceiverRuntime:
    service = record.airplay_service
    device = DeviceConfig(ip=record.ip, identifier=service.identifier, airplay_service=service,
                          client_name=record.client_name)
    return ReceiverRuntime(record.name, device, credentials, record.bind_ip)


def _env_creds_set(environ: Mapping[str, str]) -> bool:
    return bool(environ.get(CREDS_FILE_ENV, "").strip() or environ.get(CREDS_ENV, "").strip())


def _managed(cfg: Config, environ: Mapping[str, str]) -> ReceiverRuntime:
    if cfg.device is None:
        raise ConfigError(f"{CREDS_FILE_ENV}/{CREDS_ENV} is set but `device` is missing from the config: "
                          "set both to manage the receiver from the config file, or neither to use the setup wizard")
    if cfg.hls.bind_ip is None:
        raise ConfigError("hls.bind_ip is required when `device` is set in the config")
    if not _env_creds_set(environ):
        raise ConfigError(f"`device` is set in the config but no AirPlay credentials are: set {CREDS_FILE_ENV} "
                          f"or {CREDS_ENV}, or remove `device` to use the setup wizard")
    credentials = load_credentials(environ=environ)
    service = cfg.device.airplay_service
    name = service.name if service is not None else DEFAULT_RECEIVER_NAME
    return ReceiverRuntime(name, cfg.device, credentials, cfg.hls.bind_ip)


def resolve_receiver(cfg: Config, environ: Mapping[str, str] | None, data_dir: Path) -> ReceiverBoot:
    """Managed by the config, set up by the wizard, or not set up yet. Raises ConfigError."""
    environ = os.environ if environ is None else environ
    if cfg.device is not None or _env_creds_set(environ):
        return ReceiverBoot(managed=True, runtime=_managed(cfg, environ))
    saved = receiver_store.load(data_dir)
    if saved is None:
        return ReceiverBoot(managed=False, runtime=None)
    runtime = runtime_from_record(*saved)
    if cfg.hls.bind_ip is not None:
        runtime = replace(runtime, bind_ip=cfg.hls.bind_ip)
    return ReceiverBoot(managed=False, runtime=runtime)


# ---- live swap ------------------------------------------------------------------


class ReceiverNotReady(Exception):
    """No receiver is set up (or the wizard has it): nothing can play."""


class SenderLike(Protocol):
    async def play(self, url: str) -> Any: ...


class EndpointLike(Protocol):
    async def bind(self, ip: str | None) -> None: ...


SenderFactory = Callable[[ReceiverRuntime], SenderLike]


class ReceiverSlot:
    """The receiver in use. `apply` swaps it live: later plays use the new device and
    credentials, and the HLS site moves to the new address; a session already open keeps
    its own connection. If the new site cannot bind, nothing changes and `apply` raises."""

    def __init__(self, sender_factory: SenderFactory, url_for: Callable[[str], str],
                 endpoint: EndpointLike | None = None) -> None:
        self._factory = sender_factory
        self._url_for = url_for
        self._endpoint = endpoint
        self._runtime: ReceiverRuntime | None = None
        self._sender: SenderLike | None = None

    @property
    def current(self) -> ReceiverRuntime | None:
        return self._runtime

    @property
    def sender(self) -> SenderLike | None:
        return self._sender

    async def apply(self, runtime: ReceiverRuntime | None) -> None:
        sender = None if runtime is None else self._factory(runtime)
        if self._endpoint is not None:
            await self._endpoint.bind(None if runtime is None else runtime.bind_ip)
        self._runtime, self._sender = runtime, sender

    def base_url(self) -> str:
        if self._runtime is None:
            raise ReceiverNotReady("no receiver is set up")
        return self._url_for(self._runtime.bind_ip)


class SlotSender:
    """The runner's sender: each play goes to whatever receiver the slot holds now."""

    def __init__(self, slot: ReceiverSlot) -> None:
        self._slot = slot

    async def play(self, url: str) -> Any:
        sender = self._slot.sender
        if sender is None:
            raise ReceiverNotReady("no receiver is set up")
        return await sender.play(url)
