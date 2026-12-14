"""An offline RTSP camera for the composite path: a synthetic H.264 stream, served over RTSP-over-TCP in bursts.

The picture is testsrc2 (for motion) with a frame counter burned into its top bar as COUNTER_BITS black/white
blocks, so every decoded frame of the composite's output names the source frame it shows. ffmpeg's own RTP
muxer packetizes the stream (so B-frames and FU-A fragments are exactly what a camera's RTP looks like), and a
tiny stdlib RTSP server replays those packets interleaved on the RTSP connection in decode order, releasing them
in bursts the way a camera's RTSP over TCP arrives.
"""

from __future__ import annotations

import asyncio
import random
import re
import shutil
import socket
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from director.remuxer import PLAYLIST

SOURCE_W, SOURCE_H = 640, 360
SOURCE_FPS = 30
COUNTER_BITS = 11  # 2048 frames: past any stream the fixture plays
BAR_H = 48  # source rows of the counter bar
_UDP_BUF = 8 << 20
_RTP_HEADER = 12


@dataclass(frozen=True)
class RtpStream:
    sdp: str
    units: tuple[tuple[bytes, ...], ...]  # access units in decode order, each its RTP packets


def _counter_filter() -> str:
    """Bit i of the frame number fills the i-th of COUNTER_BITS columns of the top bar (luma 255 or 0, grey chroma)."""
    bit = f"255*mod(floor(N/pow(2,floor(X*{COUNTER_BITS}/W))),2)"
    return (f"format=yuv420p,geq=lum='if(lt(Y,{BAR_H}),{bit},lum(X,Y))'"
            f":cb='if(lt(Y,{BAR_H // 2}),128,cb(X,Y))':cr='if(lt(Y,{BAR_H // 2}),128,cr(X,Y))'")


def encode_rtp(seconds: float, b_frames: int) -> RtpStream:
    """Encode `seconds` of the counter stream with `b_frames` B-frames (forced, not adaptive) and GOP 60, and
    capture ffmpeg's RTP packets over loopback UDP. A lost packet raises: the fixture must replay all of them."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock, tempfile.TemporaryDirectory() as tmp:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, _UDP_BUF)
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(0.5)
        port = sock.getsockname()[1]
        sdp_path = Path(tmp) / "stream.sdp"
        proc = subprocess.Popen([
            "ffmpeg", "-nostdin", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc2=s={SOURCE_W}x{SOURCE_H}:r={SOURCE_FPS}:d={seconds}",
            "-vf", _counter_filter(), "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high",
            "-bf", str(b_frames), "-x264-params", "b-adapt=0", "-g", "60", "-b:v", "2M",
            "-f", "rtp", "-payload_type", "96", "-sdp_file", str(sdp_path), f"rtp://127.0.0.1:{port}?pkt_size=1200",
        ])
        packets = []
        while True:
            try:
                packets.append(sock.recv(65536))
            except TimeoutError:
                if proc.poll() is not None:
                    break
        if proc.wait() != 0:
            raise RuntimeError(f"ffmpeg rtp encode exited {proc.returncode}")
        sdp = sdp_path.read_text()
    seqs = [int.from_bytes(p[2:4], "big") for p in packets]
    if any((b - a) % 65536 != 1 for a, b in zip(seqs, seqs[1:])):
        raise RuntimeError("lost RTP packets on loopback")
    return RtpStream(sdp, _access_units(packets))


def _access_units(packets: list[bytes]) -> tuple[tuple[bytes, ...], ...]:
    """Group packets into access units: the RTP marker bit ends one."""
    units, current = [], []
    for packet in packets:
        current.append(packet)
        if packet[1] & 0x80:
            units.append(tuple(current))
            current = []
    return tuple(units)


def _session_sdp(sdp: str) -> str:
    """ffmpeg's SDP for its UDP target, made servable over RTSP: any address, one control track."""
    lines = [line for line in sdp.strip().splitlines() if not line.startswith(("c=", "a=control"))]
    lines = [re.sub(r"^m=video \d+", "m=video 0", line) for line in lines]
    return "\r\n".join([*lines, "c=IN IP4 0.0.0.0", "a=control:track0"]) + "\r\n"


class BurstyRtspServer:
    """Serves one RtpStream to each client that PLAYs it: access unit k is due at k/SOURCE_FPS after PLAY, but due
    units are released only at burst ticks spaced uniformly in `burst_s` (seeded, so a run is repeatable)."""

    def __init__(self, stream: RtpStream, burst_s: tuple[float, float], seed: int = 1) -> None:
        self._stream = stream
        self._burst_s = burst_s
        self._seed = seed
        self._server: asyncio.base_events.Server | None = None
        self._tasks: set[asyncio.Task] = set()
        self.played_at: float | None = None  # the loop time of the first PLAY: source frame k is due k/SOURCE_FPS later

    async def __aenter__(self) -> str:
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        port = self._server.sockets[0].getsockname()[1]
        return f"rtsp://127.0.0.1:{port}/cam"

    async def __aexit__(self, *exc: object) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._server.close()
        await self._server.wait_closed()

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._tasks.add(task := asyncio.current_task())
        try:
            while request := await _read_request(reader):
                method, url, headers = request
                cseq = headers.get("cseq", "0")
                extra: list[str] = []
                body = ""
                if method == "DESCRIBE":
                    body = _session_sdp(self._stream.sdp)
                    extra = [f"Content-Base: {url}/", "Content-Type: application/sdp"]
                elif method == "SETUP":
                    extra = ["Transport: RTP/AVP/TCP;unicast;interleaved=0-1", "Session: 1"]
                elif method == "OPTIONS":
                    extra = ["Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN, GET_PARAMETER"]
                elif method == "PLAY":
                    extra = ["Session: 1", "Range: npt=0.000-"]
                _respond(writer, cseq, extra, body)
                await writer.drain()
                if method == "PLAY":
                    self._tasks.add(asyncio.create_task(self._play(writer)))
                elif method == "TEARDOWN":
                    break
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            self._tasks.discard(task)
            writer.close()

    async def _play(self, writer: asyncio.StreamWriter) -> None:
        loop = asyncio.get_running_loop()
        rng = random.Random(self._seed)
        start, sent = loop.time(), 0
        if self.played_at is None:
            self.played_at = start
        units = self._stream.units
        try:
            while sent < len(units):
                await asyncio.sleep(rng.uniform(*self._burst_s))
                due = min(len(units), int((loop.time() - start) * SOURCE_FPS) + 1)
                for unit in units[sent:due]:
                    for packet in unit:
                        writer.write(b"$\x00" + len(packet).to_bytes(2, "big") + packet)
                sent = max(sent, due)
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass


async def _read_request(reader: asyncio.StreamReader) -> tuple[str, str, dict[str, str]] | None:
    """One RTSP request (interleaved data from the client, i.e. RTCP, is skipped), or None at EOF."""
    while True:
        first = await reader.read(1)
        if not first:
            return None
        if first == b"$":
            header = await reader.readexactly(3)
            await reader.readexactly(int.from_bytes(header[1:], "big"))
            continue
        head = first + await reader.readuntil(b"\r\n\r\n")
        lines = head.decode(errors="replace").split("\r\n")
        method, url, _ = lines[0].split(" ", 2)
        headers = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:] if line)}
        if length := int(headers.get("content-length", "0")):
            await reader.readexactly(length)
        return method, url, headers


def _respond(writer: asyncio.StreamWriter, cseq: str, extra: list[str], body: str) -> None:
    lines = ["RTSP/1.0 200 OK", f"CSeq: {cseq}", *extra]
    if body:
        lines.append(f"Content-Length: {len(body.encode())}")
    writer.write(("\r\n".join(lines) + "\r\n\r\n" + body).encode())


def snapshot_hls(out_dir: Path, dest: Path) -> Path:
    """Copy a live HLS output and close its playlist (ENDLIST), so a decoder reads it once instead of polling."""
    shutil.copytree(out_dir, dest, dirs_exist_ok=True)
    playlist = dest / PLAYLIST
    playlist.write_text(playlist.read_text().rstrip() + "\n#EXT-X-ENDLIST\n")
    return playlist


MARKER_ROWS = 32  # overlay rows a test may paint (the header strip, over the fitted video's top bar of padding)
_DECODE_SIDE = 272  # the output is read at a quarter scale: plenty for the counter's blocks and the marker


@dataclass(frozen=True)
class OutputFrame:
    counter: int  # the source frame shown
    marked: bool  # the overlay's marker strip is painted (white) in this frame


def read_frames(playlist: Path, side: int) -> list[OutputFrame]:
    """Decode every frame of an HLS output (no frame-rate conversion) and read the burned-in counter and the
    overlay marker of each.

    The composite fits the source to a `side` square: scaled by side/SOURCE_W, centred vertically. Each counter
    bit is read at the centre of its block; the marker in the middle of the overlay's top MARKER_ROWS.
    """
    k = _DECODE_SIDE / side
    out = subprocess.run([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(playlist), "-fps_mode", "passthrough",
        "-vf", f"scale={_DECODE_SIDE}:{_DECODE_SIDE}", "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ], check=True, capture_output=True).stdout
    scale = side / SOURCE_W
    bar_y = round(((side - SOURCE_H * scale) / 2 + BAR_H * scale / 2) * k)
    marker_y = round(MARKER_ROWS / 2 * k)
    centres = [round((i + 0.5) * _DECODE_SIDE / COUNTER_BITS) for i in range(COUNTER_BITS)]
    size = _DECODE_SIDE * _DECODE_SIDE
    frames = [out[i:i + size] for i in range(0, len(out), size)]

    def read(frame: bytes) -> OutputFrame:
        bar, top = bar_y * _DECODE_SIDE, marker_y * _DECODE_SIDE
        return OutputFrame(sum(1 << i for i, x in enumerate(centres) if frame[bar + x] >= 128),
                           frame[top + _DECODE_SIDE // 2] >= 128)

    return [read(f) for f in frames]
