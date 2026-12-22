"""Mask credentials in text that may contain a source URL (logs, ffmpeg stderr, error strings)."""

from __future__ import annotations

import re
from urllib.parse import quote, unquote

MASK = "***"
# scheme://authority path ?query #fragment. Quotes and brackets end a URL, and so does trailing
# sentence punctuation ("...m3u8?t=1: 403"), which the final lookahead leaves outside the match.
_STOP = r"\s\"'<>)\]"
_URL = re.compile(
    rf"(?P<scheme>(?:https?|rtsps?)://)(?P<authority>(?:\[[^\]\s]*\]|[^{_STOP}/?#])*)(?P<path>[^{_STOP}?#]*?)"
    rf"(?P<query>\?[^{_STOP}#]*?)?(?:#[^{_STOP}]*?)?(?=[.,;:]*(?:[{_STOP}]|$))",
    re.IGNORECASE,
)


# Userinfo first, before any punctuation rule can end the URL early: a password may hold ) ' ] etc.
# Greedy up to the last '@' inside the authority, which ends at whitespace, '/', '?' or '#'.
_USERINFO = re.compile(r"(?P<scheme>(?:https?|rtsps?)://)[^\s/?#]*@", re.IGNORECASE)


def _mask(match: re.Match[str]) -> str:
    authority = match["authority"]
    if "@" in authority:  # userinfo may itself contain '@'; the host starts after the last one
        authority = f"{MASK}@{authority.rsplit('@', 1)[1]}"
    query = MASK_QUERY if match["query"] else ""
    return f"{match['scheme']}{authority}{match['path']}{query}"


MASK_QUERY = f"?{MASK}"


def redact_urls(text: str) -> str:
    """Replace userinfo and query strings of every http(s) or rtsp(s) URL in `text` with `***`."""
    masked = _USERINFO.sub(lambda m: f"{m['scheme']}{MASK}@", text)
    return _URL.sub(_mask, masked)


def redact_tile_url(text: str, key: str | None) -> str:
    """`redact_urls`, and also mask a tile API key wherever it sits (path or query, raw or encoded)."""
    if key:
        for form in {key, quote(key, safe=""), quote(key)}:
            text = text.replace(form, MASK)
    return redact_urls(text)


# Query parameters whose value is a credential: token, api_key, password, X-Amz-Signature, …
_SECRET_PARAM = re.compile(r"token|key|secret|pass|pwd|^pw$|auth|sig|cred|jwt|session", re.IGNORECASE)


def _mask_param(param: str) -> str:
    name, _, value = param.partition("=")
    return f"{name}={MASK}" if value and _SECRET_PARAM.search(unquote(name)) else param


def mask_url(url: str) -> str:
    """`url` as a client may see it: userinfo and secret query values become `***`, the rest is kept so
    the URL stays recognisable. Unlike `redact_urls`, which drops the whole query, for logs."""
    scheme, separator, rest = url.partition("://")
    end = next((i for i, ch in enumerate(rest) if ch in "/?#"), len(rest))
    authority, tail = rest[:end], rest[end:]
    if "@" in authority:
        authority = f"{MASK}@{authority.rsplit('@', 1)[1]}"
    before_fragment, hash_mark, fragment = tail.partition("#")
    path, question, query = before_fragment.partition("?")
    query = "&".join(map(_mask_param, query.split("&")))
    return f"{scheme}{separator}{authority}{path}{question}{query}{hash_mark}{fragment}"


def holds_mask(url: str) -> bool:
    """True when the placeholder `mask_url` puts in a URL is anywhere in its userinfo or a query value,
    percent-encoded or not: a partly edited masked URL, which must not be saved."""
    _, _, rest = url.partition("://")
    userinfo = re.split(r"[/?#]", rest, maxsplit=1)[0].rpartition("@")[0]
    query = rest.partition("#")[0].partition("?")[2]
    values = (param.partition("=")[2] for param in query.split("&"))
    return any(MASK in unquote(part) for part in (userinfo, *values))
