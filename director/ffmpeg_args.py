"""Argv fragments shared by every ffmpeg invocation."""

from __future__ import annotations

from urllib.parse import urlsplit

# Only plain network protocols: a user-supplied URL or a hostile playlist must not pivot to file: or similar.
# RTSP needs nothing more: its demuxer opens its control channel over tcp (tls for rtsps), and with
# `-rtsp_transport tcp` the RTP media is interleaved on that same connection. Without it, ffmpeg tries
# rtp/udp, which this list blocks. (Verified against a local RTSP relay with ffmpeg 9.0.)
PROTOCOL_WHITELIST = "http,https,tcp,tls,crypto"
_RTSP_SCHEMES = frozenset({"rtsp", "rtsps"})
# A camera that goes silent without closing the connection: ffmpeg's socket reads give up after this (µs), so it
# exits with an error naming the timeout, inside the remuxer's 20 s stall rule. A live camera sends many frames a second.
RTSP_IO_TIMEOUT_US = 10_000_000


def is_rtsp(url: str) -> bool:
    try:
        return urlsplit(url).scheme.lower() in _RTSP_SCHEMES
    except ValueError:
        return False


def ffmpeg_input_args(url: str) -> list[str]:
    """Options that go before `-i url`, chosen by the URL's scheme."""
    rtsp = ["-rtsp_transport", "tcp", "-timeout", str(RTSP_IO_TIMEOUT_US)] if is_rtsp(url) else []
    return ["-protocol_whitelist", PROTOCOL_WHITELIST, *rtsp]
