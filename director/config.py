"""Director configuration (YAML) and AirPlay credentials loading."""

from __future__ import annotations

import ipaddress
import logging
import os
import re
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    ValidationError,
    field_validator,
    model_validator,
)

from director.map_tiles import check_attribution, check_template
from director.redact import redact_urls

_LOGGER = logging.getLogger(__name__)

Port = Annotated[int, Field(ge=1, le=65535)]

CREDS_FILE_ENV = "HOMEVIEW_CREDS_FILE"
CREDS_ENV = "HOMEVIEW_CREDS"


# Addresses a LAN-only, unauthenticated listener may bind: RFC 1918, ULA, loopback.
LAN_BIND_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "fc00::/7", "::1/128")
)


def lan_bind_ip(value: str) -> str:
    """A specific private or loopback address; never a wildcard or public one."""
    address = ipaddress.ip_address(value)
    if address.is_unspecified:
        raise ValueError("wildcard addresses would expose the listener on every interface")
    if not any(address in net for net in LAN_BIND_NETWORKS):
        raise ValueError("must be a private (RFC 1918 / ULA) or loopback address")
    return value


_HOST_PATTERN = re.compile(r"^(?:[a-z0-9]|[a-z0-9][a-z0-9._-]*[a-z0-9]|\[[0-9a-f:.]+\])(?::[0-9]{1,5})?$")


class ConfigError(ValueError):
    """Invalid or missing configuration. The message names the offending field."""


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", use_attribute_docstrings=True)


_LOGO_HOST = re.compile(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
DEFAULT_LOGO_HOSTS = ("a.espncdn.com",)  # ESPN's CDN: where Team Tracker's team logos live
DEFAULT_CLIENT_NAME = "HomeStage"
CLIENT_NAME_MAX = 64


def validate_client_name(value: str) -> str:
    """1-64 printable characters: the name goes into a pairing HTTP header."""
    if not value.strip() or len(value) > CLIENT_NAME_MAX:
        raise ValueError(f"client_name must be 1-{CLIENT_NAME_MAX} characters and not blank")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        raise ValueError("client_name must not contain control characters")
    return value


class AirPlayServiceConfig(_Frozen):
    """The device's AirPlay mDNS service record (public TXT data, no secrets).

    Set it to connect without an mDNS scan: the HomeView ignores unicast mDNS
    queries from other subnets.
    """

    identifier: StrictStr = Field(min_length=1)
    """The receiver's AirPlay device ID, MAC-style (`AA:BB:CC:DD:EE:FF`)."""
    port: Port
    """TCP port the receiver's AirPlay service listens on."""
    name: StrictStr = "HomeView"
    """The service name the receiver advertises over mDNS."""
    properties: dict[StrictStr, StrictStr] = Field(default_factory=dict)
    """The TXT record's key/value pairs, copied from the receiver's published service record."""

    @field_validator("port", mode="before")
    @classmethod
    def _int_port(cls, value: object) -> object:
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError("must be an integer")
        return value


class DeviceConfig(_Frozen):
    ip: str
    """IP address of the receiver (the HomeView) on your LAN."""
    identifier: str | None = None
    """The receiver's AirPlay identifier; when set, it must match `airplay_service.identifier`."""
    airplay_service: AirPlayServiceConfig | None = None
    """The receiver's AirPlay service record, for connecting without an mDNS scan."""
    client_name: StrictStr = DEFAULT_CLIENT_NAME
    """Name the receiver shows while pairing and the sender name it sees. Pairings made
    under another name keep working; set this to the name used when pairing."""

    _client_name_valid = field_validator("client_name")(validate_client_name)

    @field_validator("ip")
    @classmethod
    def _valid_ip(cls, value: str) -> str:
        ipaddress.ip_address(value)
        return value

    @model_validator(mode="after")
    def _identifiers_agree(self) -> "DeviceConfig":
        svc = self.airplay_service
        if svc is not None and self.identifier and svc.identifier != self.identifier:
            raise ValueError("airplay_service.identifier must match device.identifier")
        return self


class HlsConfig(_Frozen):
    bind_ip: str | None = None
    """This host's LAN address, where the receiver fetches the playlist from; it must be a specific
    address, not a wildcard. Unset: chosen in the setup wizard (receiver.json) instead of here."""
    port: Port = 8765
    """TCP port the HLS server listens on."""
    out_dir: str = "/hls"
    """Directory the HLS segments and playlist are written to."""
    seamless_switch: bool | None = None
    """Deprecated and ignored: seamless switching is always on. Still accepted so existing configs load."""

    @field_validator("seamless_switch")
    @classmethod
    def _seamless_switch_is_ignored(cls, value: bool | None) -> bool | None:
        if value is False:
            _LOGGER.warning("hls.seamless_switch: false is ignored; seamless switching is always on")
        elif value is True:
            _LOGGER.info("hls.seamless_switch is deprecated and ignored; seamless switching is always on")
        return value

    # The HomeView fetches the playlist from this address, so it must be specific.
    @field_validator("bind_ip")
    @classmethod
    def _lan_ip(cls, value: str | None) -> str | None:
        return None if value is None else lan_bind_ip(value)

    def url_for(self, bind_ip: str) -> str:
        """The HLS base URL the receiver fetches from when the site is bound to `bind_ip`."""
        host = f"[{bind_ip}]" if ":" in bind_ip else bind_ip
        return f"http://{host}:{self.port}"


class ApiConfig(_Frozen):
    bind_ip: str
    """Address the web UI and API bind to. The API is unauthenticated: use a LAN or loopback address."""
    port: Port = 8780
    """TCP port the web UI and API listen on."""

    @field_validator("bind_ip")
    @classmethod
    def _lan_ip(cls, value: str) -> str:
        return lan_bind_ip(value)


class LocationConfig(_Frozen):
    lat: float = Field(ge=-90, le=90)
    """Latitude in decimal degrees (-90 to 90), for sunset."""
    lon: float = Field(ge=-180, le=180)
    """Longitude in decimal degrees (-180 to 180), for sunset."""
    tz: str
    """IANA time zone name, such as `America/Los_Angeles`."""

    @field_validator("tz")
    @classmethod
    def _known_tz(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone {value!r}") from exc
        return value

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.tz)


class WindowConfig(_Frozen):
    before_min: int = Field(default=45, ge=0, le=720)
    """Minutes before the trigger (sunset) that the playback window opens."""
    after_min: int = Field(default=15, ge=0, le=720)
    """Minutes after the trigger (sunset) that the playback window stays open."""


class RetryConfig(_Frozen):
    count: int = Field(default=3, ge=0, le=20)
    """How many times a failed start is retried."""
    delays_s: tuple[float, ...] = Field(default=(15, 60, 180), min_length=1)
    """Seconds to wait before each retry; the last delay is reused when there are more retries than delays. When the HomeView accepts a show but never plays it, up to four quick retries (3, 3, 10 and 30 s) come first and count towards `count`."""

    @field_validator("delays_s")
    @classmethod
    def _positive(cls, value: tuple[float, ...]) -> tuple[float, ...]:
        if any(d < 0 for d in value):
            raise ValueError("delays must be >= 0")
        return value

    def delay_for(self, attempt_index: int) -> float:
        """Delay before retry number attempt_index (0-based); reuses the last delay."""
        return self.delays_s[min(attempt_index, len(self.delays_s) - 1)]


def _even(value: int) -> int:
    # 4:2:0 chroma subsampling needs even dimensions and offsets.
    if value % 2:
        raise ValueError("must be even (4:2:0)")
    return value


class CropConfig(_Frozen):
    """Source-pixel crop rectangle; enables re-encoding instead of copy."""

    x: StrictInt = Field(ge=0)
    """Left edge of the crop, in source pixels (even)."""
    y: StrictInt = Field(ge=0)
    """Top edge of the crop, in source pixels (even)."""
    w: StrictInt = Field(gt=0)
    """Crop width in source pixels (even)."""
    h: StrictInt = Field(gt=0)
    """Crop height in source pixels (even)."""

    @field_validator("x", "y", "w", "h")
    @classmethod
    def _even_values(cls, value: int) -> int:
        return _even(value)


class SizeConfig(_Frozen):
    w: StrictInt = Field(gt=0)
    """Output width in pixels (even)."""
    h: StrictInt = Field(gt=0)
    """Output height in pixels (even)."""

    @field_validator("w", "h")
    @classmethod
    def _even_values(cls, value: int) -> int:
        return _even(value)


HA_TOKEN_ENV = "HOMEVIEW_HA_TOKEN"


class HaConfig(_Frozen):
    """Home Assistant's base URL; the long-lived token comes from the env var `token_env`."""

    url: StrictStr
    """Home Assistant's base URL, such as `http://192.0.2.20:8123`; no credentials, query or fragment."""
    token_env: Annotated[StrictStr, Field(pattern=r"^[A-Z_][A-Z0-9_]*$")] = HA_TOKEN_ENV
    """Name of the environment variable that holds the long-lived access token."""

    @field_validator("url")
    @classmethod
    def _http_base(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("must be an http(s) URL with a host")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("must not carry credentials, a query or a fragment")
        return value

    @property
    def ws_url(self) -> str:
        parts = urlsplit(self.url)
        scheme = "wss" if parts.scheme == "https" else "ws"
        return urlunsplit((scheme, parts.netloc, parts.path.rstrip("/") + "/api/websocket", "", ""))


class MapTilesConfig(_Frozen):
    """YAML defaults for map tiles; the web UI's saved values win over these."""

    url_template: StrictStr | None = None
    """Tile URL template with `{z}`, `{x}` and `{y}` placeholders."""
    attribution: StrictStr | None = None
    """Credit line drawn on the map."""
    key_env: StrictStr | None = None
    """Name of an env var holding the tile API key, used when no key is saved in settings."""

    @field_validator("url_template")
    @classmethod
    def _template(cls, value: str | None) -> str | None:
        if value is not None and (msg := check_template(value)):
            raise ValueError(msg)
        return value

    @field_validator("attribution")
    @classmethod
    def _attribution(cls, value: str | None) -> str | None:
        if value is not None and (msg := check_attribution(value)):
            raise ValueError(msg)
        return value

    @field_validator("key_env")
    @classmethod
    def _env_name(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[A-Z_][A-Z0-9_]{0,127}", value):
            raise ValueError("must be an environment variable name like HOMEVIEW_TILE_KEY")
        return value


class Config(_Frozen):
    device: DeviceConfig | None = None
    """The receiver (HomeView) to play on. Unset: the receiver is set up in the web UI
    (`director.receiver_store`) instead."""
    hls: HlsConfig
    """The HLS server the receiver pulls the stream from."""
    api: ApiConfig
    """The web UI and API server."""
    source_url: str | None = None
    """Optional first camera stream (HLS or RTSP URL). With none, first start seeds no Camera source or Golden hour rule
    (the Gallery adds them)."""
    location: LocationConfig
    """Where the home is, for sunset and time zones."""
    window: WindowConfig = WindowConfig()
    """Minutes around the trigger that the playback window covers."""
    retry: RetryConfig = RetryConfig()
    """How failed starts are retried."""
    state_path: str
    """File the director keeps its run state in."""
    settings_path: str | None = None
    """Where the web UI's `settings.json` lives. Unset: next to `state_path`."""
    crop: CropConfig | None = None
    """Source-pixel crop rectangle; setting it makes the director re-encode instead of copying the stream."""
    output_size: SizeConfig | None = None
    """Size to scale the output to, when re-encoding."""
    ffmpeg_threads: int = Field(default=2, ge=1, le=64, strict=True)
    """Caps ffmpeg decoder, filter and encoder threads on the re-encode path (RAM scales with them)."""
    allowed_hosts: list[StrictStr] | None = None
    """Host header values the web API answers to (DNS-rebinding guard). Unset: the built-in defaults."""
    ha: HaConfig | None = None
    """Home Assistant link for `ha_state` rules. Absent: those rules never match."""
    map_tiles: MapTilesConfig | None = None
    """Map tile defaults for info cards. Absent: CARTO Dark Matter (`director.map_tiles`)."""
    logo_hosts: tuple[StrictStr, ...] = DEFAULT_LOGO_HOSTS
    """Hosts a score activity may fetch team logos from (https only, no redirects). The logo URLs come from
    Home Assistant, so anything not listed falls back to a crest."""

    @field_validator("logo_hosts")
    @classmethod
    def _logo_hosts(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        hosts = tuple(v.strip().lower() for v in value)
        for host in hosts:
            if not _LOGO_HOST.match(host):
                raise ValueError(f"{host!r} must be a bare host name, without scheme, port or path")
        return hosts

    @field_validator("allowed_hosts")
    @classmethod
    def _host_list(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        hosts = [v.strip().lower() for v in value]
        if not hosts:
            raise ValueError("must not be empty (omit it for the defaults)")
        for host in hosts:
            if not _HOST_PATTERN.match(host):
                raise ValueError(f"{host!r} must be a bare host or host:port, without scheme or path")
        return hosts

    @property
    def resolved_allowed_hosts(self) -> list[str]:
        if self.allowed_hosts is not None:
            return list(self.allowed_hosts)
        ip, port = self.api.bind_ip, self.api.port
        own = f"[{ip}]" if ":" in ip else ip
        return [f"{own}:{port}", f"localhost:{port}", f"127.0.0.1:{port}"]

    @property
    def resolved_settings_path(self) -> str:
        return self.settings_path or str(Path(self.state_path).with_name("settings.json"))

    @model_validator(mode="after")
    def _crop_needs_output_size(self) -> "Config":
        if self.crop is not None and self.output_size is None:
            raise ValueError("output_size is required when crop is set")
        if self.output_size is not None and self.crop is None:
            raise ValueError("output_size only applies with crop; set crop too")
        return self


def _field_errors(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        field = ".".join(str(p) for p in err["loc"])
        parts.append(f"{field}: {err['msg']}")
    return "; ".join(parts)


_QUOTED = re.compile(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*\"""")
# What the parser quotes of its own: a single character, or a token name such as '<scalar>'.
_PARSER_WORD = re.compile(r"""(['"])(?:\\.|[^\\]|<[a-z ]+>)\1""")


def _unquote_source(match: re.Match[str]) -> str:
    """Drop a quoted span that may be a piece of the file (an alias, a tag)."""
    return match[0] if _PARSER_WORD.fullmatch(match[0]) else "'...'"


def _yaml_problem(exc: Exception) -> str:
    """What is wrong and where, never the line itself: any line may hold a password."""
    if not isinstance(exc, yaml.MarkedYAMLError) or exc.problem_mark is None:
        position = getattr(exc, "position", None)
        return "unreadable value" if position is None else f"unreadable character at position {position}"
    mark = exc.problem_mark
    problem = _QUOTED.sub(_unquote_source, exc.problem or "syntax error")
    return f"{problem} at line {mark.line + 1}, column {mark.column + 1}"


def parse_config(text: str, label: str | Path) -> Config:
    """Validate YAML `text` as the config; `label` names it in errors. Raises ConfigError naming bad fields."""
    try:
        raw = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError) as exc:  # ValueError: a tag such as !!int on a non-number
        raise ConfigError(f"config {label} is not valid YAML: {_yaml_problem(exc)}") from None
    if not isinstance(raw, dict):
        raise ConfigError(f"config {label} must be a mapping")
    try:
        return Config.model_validate(raw)
    except ValidationError as exc:
        # A rejected value or key is repeated in the message, and may be a URL with a password.
        raise ConfigError(f"invalid config: {redact_urls(_field_errors(exc))}") from None


def load_config(path: str | Path) -> Config:
    """Load and validate the YAML config. Raises ConfigError naming bad fields."""
    try:
        text = Path(path).read_text()
    except OSError as exc:
        raise ConfigError(f"cannot read config {path}: {exc.strerror}") from exc
    return parse_config(text, path)


class Credentials:
    """AirPlay pairing credentials. Never rendered by repr()/str()."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        """The raw credential string, for handing to pyatv only."""
        return self._value

    def __repr__(self) -> str:
        return "Credentials(<redacted>)"

    __str__ = __repr__


def load_credentials(
    file_env: str = CREDS_FILE_ENV,
    env: str = CREDS_ENV,
    environ: Mapping[str, str] | None = None,
) -> Credentials:
    """Read creds from the file named by $file_env, else from $env."""
    environ = os.environ if environ is None else environ
    path = environ.get(file_env)
    if path:
        try:
            value = Path(path).read_text().strip()
        except OSError as exc:
            raise ConfigError(f"cannot read credentials file named by {file_env}: {exc.strerror}") from None
        source = file_env
    else:
        value = environ.get(env, "").strip()
        source = env
    if not value:
        raise ConfigError(f"no AirPlay credentials: set {file_env} or {env} (checked {source})")
    return Credentials(value)
