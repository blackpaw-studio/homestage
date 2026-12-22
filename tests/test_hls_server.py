"""Static HLS server for the remux output dir."""

import logging

import pytest
from aiohttp import web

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
    caplog.set_level(logging.DEBUG, logger="director.hls_server")
    await client.get("/index.m3u8", headers={"User-Agent": "AppleCoreMedia/1.0"})
    await client.get("/index9.m4s")
    lines = [r.getMessage() for r in caplog.records if r.name == "director.hls_server"]
    assert len(lines) == 2
    assert all("\n" not in line for line in lines)
    assert "/index.m3u8" in lines[0] and "200" in lines[0] and "AppleCoreMedia/1.0" in lines[0]
    assert "/index9.m4s" in lines[1] and "404" in lines[1]


async def test_a_hostile_user_agent_cannot_forge_log_lines(client, caplog):
    caplog.set_level(logging.DEBUG, logger="director.hls_server")
    await client.get("/index.m3u8", headers={"User-Agent": "x\u2028forged line" + "y" * 500})
    (line,) = [r.getMessage() for r in caplog.records if r.name == "director.hls_server"]
    assert "\u2028" not in line and len(line) < 400


def request_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "director.hls_server"]


async def test_the_logged_status_is_the_one_sent_for_a_conditional_get(client, caplog):
    caplog.set_level(logging.DEBUG, logger="director.hls_server")
    etag = (await client.get("/index0.m4s")).headers["ETag"]
    resp = await client.get("/index0.m4s", headers={"If-None-Match": etag})
    assert resp.status == 304
    assert " 304 " in request_lines(caplog)[-1]


async def test_the_logged_status_is_the_one_sent_for_a_range_get(client, caplog):
    caplog.set_level(logging.DEBUG, logger="director.hls_server")
    resp = await client.get("/index0.m4s", headers={"Range": "bytes=0-1"})
    assert resp.status == 206
    assert " 206 " in request_lines(caplog)[-1]


async def test_a_file_that_vanishes_before_it_is_sent_is_logged_as_the_404_sent(client, tmp_path, caplog, monkeypatch):
    real = web.FileResponse

    def vanishing(path, *args, **kwargs):
        path.unlink()  # gone between the route match and the send
        return real(path, *args, **kwargs)

    monkeypatch.setattr("director.hls_server.web.FileResponse", vanishing)
    caplog.set_level(logging.DEBUG, logger="director.hls_server")
    resp = await client.get("/index0.m4s")
    assert resp.status == 404
    assert " 404 " in request_lines(caplog)[-1]


SESSION = "0123456789abcdef0123456789abcdef"
OTHER = "fedcba9876543210fedcba9876543210"


@pytest.fixture
async def sessions(aiohttp_client, tmp_path):
    """A flat root file, one live session dir, and a secret one level above the root."""
    root = tmp_path / "hls"
    (root / SESSION).mkdir(parents=True)
    (root / "index.m3u8").write_text("#EXTM3U\nroot\n")
    (root / SESSION / "index.m3u8").write_text("#EXTM3U\nsession\n")
    (root / SESSION / "s0-init.mp4").write_bytes(b"init")
    (root / SESSION / "s0-index0.m4s").write_bytes(b"seg")
    (root / SESSION / "src-0").mkdir()
    (root / SESSION / "src-0" / "index.m3u8").write_text("#EXTM3U\nsource\n")
    (tmp_path / "secret.txt").write_text("nope")
    (root / "link").symlink_to(tmp_path, target_is_directory=True)
    return await aiohttp_client(build_hls_app(str(root)))


async def test_a_session_path_serves_that_sessions_files(sessions):
    resp = await sessions.get(f"/{SESSION}/index.m3u8")
    assert resp.status == 200 and await resp.text() == "#EXTM3U\nsession\n"
    assert (await sessions.get(f"/{SESSION}/s0-index0.m4s")).status == 200


@pytest.mark.parametrize("path", [f"/{SESSION}/index.m3u8", f"/{SESSION}/s0-init.mp4", f"/{SESSION}/s0-index0.m4s",
                                  "/index.m3u8"])
async def test_every_served_file_is_marked_no_cache(sessions, path):
    assert (await sessions.get(path)).headers["Cache-Control"] == "no-cache"


async def test_an_unknown_or_stale_session_is_404_and_never_the_current_files(sessions):
    assert (await sessions.get(f"/{OTHER}/index.m3u8")).status == 404
    assert (await sessions.get(f"/{OTHER}/s0-index0.m4s")).status == 404


@pytest.mark.parametrize("session", ["src-0", "link", "0123", SESSION.upper(), SESSION + "0"])
async def test_only_a_server_made_session_id_names_a_session(sessions, session):
    resp = await sessions.get(f"/{session}/index.m3u8")
    assert resp.status == 404
    assert "source" not in await resp.text()


@pytest.mark.parametrize("tail", ["../secret.txt", "%2e%2e/secret.txt", "..%2fsecret.txt", "src-0/index.m3u8"])
async def test_a_session_path_cannot_reach_outside_the_session_dir(sessions, tail):
    resp = await sessions.get(f"/{SESSION}/{tail}")
    assert resp.status in (403, 404)
    assert "nope" not in await resp.text() and "source" not in await resp.text()


async def test_a_session_dir_that_is_a_symlink_is_not_served(sessions, tmp_path):
    (tmp_path / "hls" / OTHER).symlink_to(tmp_path, target_is_directory=True)
    (tmp_path / "notes.m3u8").write_text("outside")
    assert (await sessions.get(f"/{OTHER}/notes.m3u8")).status == 404
