"""Static HLS server for the remux output dir."""

import logging

import pytest

from director.hls_server import build_hls_app


@pytest.fixture
async def client(aiohttp_client, tmp_path):
    (tmp_path / "index.m3u8").write_text("#EXTM3U\n")
    (tmp_path / "init.mp4").write_bytes(b"init")
    (tmp_path / "index0.m4s").write_bytes(b"seg")
    (tmp_path / "sub").mkdir()
    (tmp_path.parent / "secret.txt").write_text("nope")
    return await aiohttp_client(build_hls_app(str(tmp_path)))


async def test_playlist_content_type_and_no_cache(client):
    resp = await client.get("/index.m3u8")
    assert resp.status == 200
    assert resp.headers["Content-Type"].startswith("application/vnd.apple.mpegurl")
    assert resp.headers["Cache-Control"] == "no-cache"
    assert await resp.text() == "#EXTM3U\n"


@pytest.mark.parametrize("name, body", [("init.mp4", b"init"), ("index0.m4s", b"seg")])
async def test_segments_are_video_mp4(client, name, body):
    resp = await client.get(f"/{name}")
    assert resp.status == 200
    assert resp.headers["Content-Type"].startswith("video/mp4")
    assert await resp.read() == body


@pytest.mark.parametrize(
    "path", ["/../secret.txt", "/%2e%2e/secret.txt", "/sub/../../secret.txt", "/..%2fsecret.txt"]
)
async def test_traversal_is_refused(client, path):
    resp = await client.get(path)
    assert resp.status in (403, 404)
    assert "nope" not in await resp.text()


@pytest.mark.parametrize("path", ["/", "/sub", "/sub/"])
async def test_no_directory_listing(client, path):
    resp = await client.get(path)
    assert resp.status in (403, 404)


async def test_missing_file_and_unknown_type_are_404(client, tmp_path):
    (tmp_path / "notes.txt").write_text("x")
    assert (await client.get("/index9.m4s")).status == 404
    assert (await client.get("/notes.txt")).status == 404


async def test_only_get_and_head(client):
    assert (await client.head("/index.m3u8")).status == 200
    assert (await client.post("/index.m3u8")).status == 405


async def test_each_request_is_logged_as_one_line_with_path_status_and_agent(client, caplog):
    caplog.set_level(logging.INFO, logger="director.hls_server")
    await client.get("/index.m3u8", headers={"User-Agent": "AppleCoreMedia/1.0"})
    await client.get("/index9.m4s")
    lines = [r.getMessage() for r in caplog.records if r.name == "director.hls_server"]
    assert len(lines) == 2
    assert all("\n" not in line for line in lines)
    assert "/index.m3u8" in lines[0] and "200" in lines[0] and "AppleCoreMedia/1.0" in lines[0]
    assert "/index9.m4s" in lines[1] and "404" in lines[1]


async def test_a_hostile_user_agent_cannot_forge_log_lines(client, caplog):
    caplog.set_level(logging.INFO, logger="director.hls_server")
    await client.get("/index.m3u8", headers={"User-Agent": "x\u2028forged line" + "y" * 500})
    (line,) = [r.getMessage() for r in caplog.records if r.name == "director.hls_server"]
    assert "\u2028" not in line and len(line) < 400
