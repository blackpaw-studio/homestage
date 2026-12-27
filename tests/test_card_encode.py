"""The card encoder's real output: every segment is the length the playlist promises, whatever the picture does."""

import asyncio
import shutil

import pytest

from director.config import SizeConfig
from director.remuxer import CARD_SEGMENT_S, card_argv
from director.splice_model import parse_source_playlist

SIDE, FPS, SHOWN_S = 64, 15, 5
CUT_AT = 13  # a frame just before a keyframe is due, where a new picture used to stretch the segment by half
pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs a real ffmpeg")


async def test_a_sudden_change_of_picture_does_not_stretch_a_segment(tmp_path):
    proc = await asyncio.create_subprocess_exec(*card_argv(SizeConfig(w=SIDE, h=SIDE), FPS, threads=1), cwd=tmp_path,
                                                stdin=asyncio.subprocess.PIPE)
    dark, light = (bytes([level]) * (SIDE * SIDE * 3) for level in (10, 240))
    await proc.communicate(dark * CUT_AT + light * (SHOWN_S * FPS - CUT_AT))
    playlist = parse_source_playlist((tmp_path / "index.m3u8").read_text())
    assert [s.duration for s in playlist.segments] == [pytest.approx(CARD_SEGMENT_S)] * SHOWN_S
