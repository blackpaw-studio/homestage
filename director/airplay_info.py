"""Find a receiver across subnets: read its AirPlay `/info` when unicast mDNS gets no answer.

Spec "Discovery across subnets": the HomeView ignores mDNS from other VLANs but serves
`GET http://<ip>:7000/info` (a binary plist) to an AirPlay User-Agent. Its `txtAirPlay` is the
raw TXT record, so the result is the same service record a scan would give. The body is
untrusted: private IPv4 only, a short timeout, a size cap, a bounded plist reader that decodes
only four fields of at most MAX_PLIST_OBJECTS objects, and any failure is "not found".
Nothing from the body is logged.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from typing import Any, Protocol

import aiohttp

from director.bplist_fields import BplistError, read_fields
from director.config import LAN_BIND_NETWORKS, AirPlayServiceConfig
from director.receiver_pyatv import Found

_LOGGER = logging.getLogger(__name__)

INFO_PORT = 7000
INFO_TIMEOUT_S = 5
MAX_INFO_BYTES = 64 * 1024
MAX_PLIST_OBJECTS = 512  # a real HomeView /info is ~2 KB and far fewer objects
# Without an AirPlay User-Agent the receiver answers 403.
USER_AGENT = "AirPlay/550.10"


class HttpGet(Protocol):
    def get(self, url: str, **kwargs: Any) -> Any: ...


class _TooLarge(Exception):
    pass


def _private_ipv4(ip: str) -> bool:
    try:
        address = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return not address.is_loopback and any(address in net for net in LAN_BIND_NETWORKS)


def parse_txt(raw: bytes) -> dict[str, str]:
    """A DNS TXT record (length-prefixed `key=value` strings) as a dict; malformed entries are skipped."""
    out: dict[str, str] = {}
    i = 0
    while i < len(raw):
        size = raw[i]
        entry = raw[i + 1:i + 1 + size]
        i += 1 + size
        if len(entry) < size:
            break  # the length runs past the end
        try:
            text = entry.decode("utf-8")
        except UnicodeDecodeError:
            continue
        key, sep, value = text.partition("=")
        if sep and key:
            out[key] = value
    return out


def found_from_info(ip: str, body: bytes) -> Found | None:
    """The receiver an `/info` plist describes, or None when it isn't a usable record."""
    # Not plistlib: it decodes every object, and aliased refs amplify a small body (bplist_fields).
    try:
        info = read_fields(body, strings={"deviceID", "name", "model"}, datas={"txtAirPlay"},
                           max_objects=MAX_PLIST_OBJECTS)
    except BplistError:
        return None
    device_id, name, model, txt = info.get("deviceID"), info.get("name"), info.get("model"), info.get("txtAirPlay")
    if not (isinstance(device_id, str) and device_id and isinstance(name, str) and name and isinstance(txt, bytes)):
        return None
    try:
        record = AirPlayServiceConfig(identifier=device_id, port=INFO_PORT, name=name, properties=parse_txt(txt))
    except ValueError:
        return None
    return Found(name, model if isinstance(model, str) and model else None, ip, record)


async def _read_capped(resp: Any) -> bytes:
    if resp.content_length is not None and resp.content_length > MAX_INFO_BYTES:
        raise _TooLarge()
    chunks, total = [], 0
    async for chunk in resp.content.iter_chunked(16 * 1024):
        total += len(chunk)
        if total > MAX_INFO_BYTES:
            raise _TooLarge()
        chunks.append(chunk)
    return b"".join(chunks)


class AirPlayInfo:
    def __init__(self, http: HttpGet, timeout_s: float = INFO_TIMEOUT_S) -> None:
        self._http = http
        self._timeout_s = timeout_s

    async def fetch(self, ip: str) -> Found | None:
        """The receiver at `ip` from its `/info`, or None on any failure."""
        if not _private_ipv4(ip):
            return None
        try:
            async with self._http.get(
                f"http://{ip}:{INFO_PORT}/info", headers={"User-Agent": USER_AGENT},
                timeout=aiohttp.ClientTimeout(total=self._timeout_s), allow_redirects=False,
            ) as resp:
                if resp.status != 200:
                    _LOGGER.info("AirPlay info at %s: HTTP %d", ip, resp.status)
                    return None
                body = await _read_capped(resp)
        except _TooLarge:
            _LOGGER.info("AirPlay info at %s is over %d bytes", ip, MAX_INFO_BYTES)
            return None
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as exc:
            _LOGGER.info("AirPlay info at %s: %s", ip, type(exc).__name__)
            return None
        found = found_from_info(ip, body)
        if found is None:
            _LOGGER.info("AirPlay info at %s is not a usable receiver record", ip)
        return found
