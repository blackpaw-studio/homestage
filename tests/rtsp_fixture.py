"""An offline RTSP camera for the composite path: a synthetic H.264 stream, served over RTSP-over-TCP in bursts.

The picture is testsrc2 (for motion) with a frame counter burned into its top bar as COUNTER_BITS black/white
blocks, so every decoded frame of the composite's output names the source frame it shows. ffmpeg's own RTSP
muxer packetizes the stream (so B-frames and FU-A fragments are exactly what a camera's RTP looks like) and
publishes it over TCP to a capture server here; a tiny stdlib RTSP server then replays those packets interleaved
on the RTSP connection in decode order, releasing them in bursts the way a camera's RTSP over TCP arrives.
"""

from __future__ import annotations

import asyncio
import random
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from director.remuxer import PLAYLIST

SOURCE_W, SOURCE_H = 640, 360
SOURCE_FPS = 30
COUNTER_BITS = 11  # 2048 frames: past any stream the fixture plays
BAR_H = 48  # source rows of the counter bar
ENCODE_TIMEOUT_S = 30  # the encode runs unpaced: ~1-3 s for 14 s of stream on an M4 Pro, more under load


@dataclass(frozen=True)
class RtpStream:
    sdp: str
    units: tuple[tuple[bytes, ...], ...]  # access units in decode order, each its RTP packets


@dataclass(frozen=True)
class Request:
    method: str
    url: str
    headers: dict[str, str]
    body: str


@dataclass(frozen=True)
class Interleaved:
    channel: int
    payload: bytes


def _counter_filter() -> str:
    """Bit i of the frame number fills the i-th of COUNTER_BITS columns of the top bar (luma 255 or 0, grey chroma)."""
    bit = f"255*mod(floor(N/pow(2,floor(X*{COUNTER_BITS}/W))),2)"
    return (f"format=yuv420p,geq=lum='if(lt(Y,{BAR_H}),{bit},lum(X,Y))'"
            f":cb='if(lt(Y,{BAR_H // 2}),128,cb(X,Y))':cr='if(lt(Y,{BAR_H // 2}),128,cr(X,Y))'")


class _Capture:
    """The receiving end of ffmpeg's RTSP publish (ANNOUNCE, SETUP, RECORD): the SDP and every RTP packet, in
    the order sent. TCP is lossless and back-pressures the encoder, so no pacing or socket buffer is involved."""

    def __init__(self) -> None:
        self.sdp = ""
        self.packets: list[bytes] = []
        self.finished = asyncio.Event()

    async def client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while message := await _read_message(reader):
                if isinstance(message, Interleaved):
                    if message.channel == 0:
                        self.packets.append(message.payload)
                    continue
                if message.method == "ANNOUNCE":
                    self.sdp = message.body
                extra = {"SETUP": ["Transport: RTP/AVP/TCP;unicast;interleaved=0-1;mode=record", "Session: 1"],
                         "RECORD": ["Session: 1"]}.get(message.method, [])
                _respond(writer, message.headers.get("cseq", "0"), extra, "")
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()
            self.finished.set()


async def encode_rtp(seconds: float, b_frames: int) -> RtpStream:
    """Encode `seconds` of the counter stream with `b_frames` B-frames (forced, not adaptive) and GOP 60, and
    capture ffmpeg's RTP packets as it publishes them over RTSP/TCP. A sequence gap raises: the fixture must
    replay all of them."""
    capture = _Capture()
    server = await asyncio.start_server(capture.client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc2=s={SOURCE_W}x{SOURCE_H}:r={SOURCE_FPS}:d={seconds}",
            "-vf", _counter_filter(), "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high",
            "-bf", str(b_frames), "-x264-params", "b-adapt=0", "-g", "60", "-b:v", "2M", "-pkt_size", "1200",
            "-f", "rtsp", "-rtsp_transport", "tcp", f"rtsp://127.0.0.1:{port}/cam",
            stdin=subprocess.DEVNULL)
        if await asyncio.wait_for(proc.wait(), ENCODE_TIMEOUT_S) != 0:
            raise RuntimeError(f"ffmpeg rtsp publish exited {proc.returncode}")
        await asyncio.wait_for(capture.finished.wait(), ENCODE_TIMEOUT_S)
    finally:
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.wait()
        server.close()
        await server.wait_closed()
    seqs = [int.from_bytes(p[2:4], "big") for p in capture.packets]
    if not seqs or any((b - a) % 65536 != 1 for a, b in zip(seqs, seqs[1:])):
        raise RuntimeError(f"RTP capture is empty or has gaps ({len(seqs)} packets)")
    return RtpStream(capture.sdp, _access_units(capture.packets))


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
    """The publisher's SDP, made servable: any address, one control track."""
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
            while message := await _read_message(reader):
                if isinstance(message, Interleaved):
                    continue  # the client's RTCP
                method, url, cseq = message.method, message.url, message.headers.get("cseq", "0")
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


async def _read_message(reader: asyncio.StreamReader) -> Request | Interleaved | None:
    """One RTSP request or interleaved packet, or None at EOF."""
    first = await reader.read(1)
    if not first:
        return None
    if first == b"$":
        header = await reader.readexactly(3)
        return Interleaved(header[0], await reader.readexactly(int.from_bytes(header[1:], "big")))
    head = first + await reader.readuntil(b"\r\n\r\n")
    lines = head.decode(errors="replace").split("\r\n")
    method, url, _ = lines[0].split(" ", 2)
    headers = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:] if line)}
    length = int(headers.get("content-length", "0"))
    body = (await reader.readexactly(length)).decode(errors="replace") if length else ""
    return Request(method, url, headers, body)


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
