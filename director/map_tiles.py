"""Map tile settings: an XYZ URL template, its attribution, and an optional write-only API key.

The key is a secret. It never appears in a repr, an API response or a log line (see
director.redact.redact_tile_url). The tile cache is keyed by the template, never the key.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

# CARTO Dark Matter, keyed form: keyless tiles return an "API KEY REQUIRED" placeholder since
# 2026. Format from https://carto.com/basemaps/ and CARTO's Voyager post.
DEFAULT_URL_TEMPLATE = "https://basemaps.cartocdn.com/rastertiles/dark_all/{z}/{x}/{y}.png?key={key}"
DEFAULT_ATTRIBUTION = "© OpenStreetMap contributors © CARTO"
MAX_TEMPLATE_LENGTH = 2048
MAX_ATTRIBUTION_LENGTH = 120
MAX_KEY_LENGTH = 256
SUBDOMAINS = "abcd"
REQUIRED = ("{z}", "{x}", "{y}")
KEY = "{key}"
_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_ALLOWED = frozenset({"{z}", "{x}", "{y}", "{s}", "{r}", KEY})
_SAMPLE = {"{z}": "0", "{x}": "0", "{y}": "0", "{s}": "a", "{r}": "", KEY: "k"}
TEMPLATE_HELP = "needs {z}, {x} and {y}, for example https://tiles.example.org/{z}/{x}/{y}.png"


@dataclass(frozen=True)
class MapTiles:
    url_template: str = DEFAULT_URL_TEMPLATE
    attribution: str = DEFAULT_ATTRIBUTION
    api_key: str | None = field(default=None, repr=False)

    @property
    def needs_key(self) -> bool:
        return KEY in self.url_template

    def usable(self, key: str | None) -> bool:
        """Whether maps can be drawn: a keyed template with no key counts as no map."""
        return bool(key) or not self.needs_key


def check_template(template: str) -> str | None:
    """None when the template is a usable http(s) XYZ URL, else a user-facing message."""
    if len(template) > MAX_TEMPLATE_LENGTH:
        return f"must be at most {MAX_TEMPLATE_LENGTH} characters"
    if any(ch.isspace() or ord(ch) < 32 for ch in template):
        return "must be a single URL without spaces"
    unknown = set(_PLACEHOLDER.findall(template)) - _ALLOWED
    if unknown:
        return f"unknown placeholder {sorted(unknown)[0]}: use {{z}}, {{x}}, {{y}}, {{s}}, {{r}} or {{key}}"
    if not all(p in template for p in REQUIRED):
        return TEMPLATE_HELP
    sample = _PLACEHOLDER.sub(lambda m: _SAMPLE[m.group(0)], template)
    try:
        parts = urlsplit(sample)
        host = parts.hostname
    except ValueError:
        return "must be a valid http(s) URL"
    if parts.scheme not in ("http", "https"):
        return "must be an http(s) URL"
    if not host or "{" in urlsplit(template).netloc.replace("{s}", ""):
        return "must have a host"
    return None


def check_attribution(text: str) -> str | None:
    if len(text) > MAX_ATTRIBUTION_LENGTH:
        return f"must be at most {MAX_ATTRIBUTION_LENGTH} characters"
    if any(ord(ch) < 32 for ch in text):
        return "must be one line of text"
    return None


def check_key(key: str) -> str | None:
    if len(key) > MAX_KEY_LENGTH or any(ch.isspace() or ord(ch) < 32 for ch in key):
        return f"must be at most {MAX_KEY_LENGTH} characters, without spaces"
    return None


def resolve_key(tiles: MapTiles, key_env: str | None, environ: Mapping[str, str]) -> str | None:
    """The stored key, else the YAML-named env var's value, else None."""
    if tiles.api_key:
        return tiles.api_key
    if key_env:
        return environ.get(key_env) or None
    return None


def tile_url(template: str, z: int, x: int, y: int, key: str | None) -> str:
    """One tile's URL. {s} rotates a–d by tile, {r} (retina suffix) is empty, {key} is URL-encoded."""
    values = {"{z}": str(z), "{x}": str(x), "{y}": str(y), "{s}": SUBDOMAINS[(x + y) % len(SUBDOMAINS)],
              "{r}": "", KEY: quote(key or "", safe="")}
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(0), m.group(0)), template)
