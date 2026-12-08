"""The receiver setup API: shapes, the origin guard, managed mode, input limits, write-only credentials."""

from __future__ import annotations

import json
import logging

import pytest

from director.api import build_api_app
from director.api_receiver import install_receiver
from tests.test_receiver_setup import SENTINEL, Rig

HOST = "127.0.0.1:8780"
HEADERS = {"Host": HOST}
JSON = {"Content-Type": "application/json"}
MUTATING = [
    ("/api/receiver/discover", {}),
    ("/api/receiver/scan", {"ip": "192.168.4.226"}),
    ("/api/receiver/pair/start", {"receiver": "AA:BB:CC:DD:EE:01"}),
    ("/api/receiver/pair/finish", {"session_id": "x", "pin": "1234"}),
    ("/api/receiver/pair/cancel", {}),
    ("/api/receiver/test", {"session_id": "x", "bind_ip": "192.168.4.15"}),
    ("/api/receiver/commit", {"session_id": "x"}),
    ("/api/receiver/abort", {}),
]


@pytest.fixture
async def rig(tmp_path):
    async with Rig(tmp_path) as rig:
        yield rig


async def client_for(aiohttp_client, rig: Rig, managed: bool = False):
    if managed:
        rig.setup._managed = True
    app = build_api_app(rig.runner, [HOST])
    install_receiver(app, rig.setup)
    return await aiohttp_client(app, headers=HEADERS)


async def post(client, path, body=None, **kw):
    return await client.post(path, data=json.dumps(body or {}), headers={**JSON, **kw.pop("headers", {})}, **kw)


async def test_get_receiver_returns_exactly_the_spec_keys(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    body = await (await client.get("/api/receiver")).json()
    assert body == {"configured": True, "managed_by_config": False, "name": "Old", "ip": "192.168.4.200",
                    "model": None, "bind_ip": "192.168.4.15", "client_name": "HomeStage"}


async def test_discover_and_scan_shapes(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    found = await (await post(client, "/api/receiver/discover")).json()
    assert found == {"receivers": [{"id": "AA:BB:CC:DD:EE:01", "name": "Living Room", "model": "HomeAccessory17,1",
                                    "ip": "192.168.4.226", "homeview": True}]}
    hit = await post(client, "/api/receiver/scan", {"ip": "192.168.4.226"})
    assert hit.status == 200 and (await hit.json())["receiver"]["name"] == "Living Room"
    miss = await post(client, "/api/receiver/scan", {"ip": "192.168.4.99"})
    assert miss.status == 404 and await miss.json() == {"error": "not_found"}


@pytest.mark.parametrize("ip", ["8.8.8.8", "127.0.0.1", "0.0.0.0", "169.254.1.1", "fd00::1", "192.0.2", "x", 5])
async def test_scan_accepts_only_private_ipv4(aiohttp_client, rig, ip):
    client = await client_for(aiohttp_client, rig)
    resp = await post(client, "/api/receiver/scan", {"ip": ip})
    assert resp.status == 400 and await resp.json() == {"error": "bad_ip"}
    assert all(s["hosts"] is None or s["hosts"] != [ip] for s in rig.pyatv.scans)


@pytest.mark.parametrize("pin", ["123", "12345", "abcd", "١٢٣٤", 1234, ""])
async def test_a_malformed_pin_is_400(aiohttp_client, rig, pin):
    client = await client_for(aiohttp_client, rig)
    await post(client, "/api/receiver/discover")
    sid = (await (await post(client, "/api/receiver/pair/start", {"receiver": "AA:BB:CC:DD:EE:01"})).json())["session_id"]
    resp = await post(client, "/api/receiver/pair/finish", {"session_id": sid, "pin": pin})
    assert resp.status == 400 and await resp.json() == {"error": "bad_pin"}


async def test_errors_are_codes(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    await post(client, "/api/receiver/discover")
    sid = (await (await post(client, "/api/receiver/pair/start", {"receiver": "AA:BB:CC:DD:EE:01"})).json())["session_id"]
    busy = await post(client, "/api/receiver/pair/start", {"receiver": "AA:BB:CC:DD:EE:01"})
    assert busy.status == 409 and await busy.json() == {"error": "busy"}
    wrong = await post(client, "/api/receiver/pair/finish", {"session_id": sid, "pin": "9999"})
    assert wrong.status == 422 and await wrong.json() == {"error": "pin_mismatch"}
    nosession = await post(client, "/api/receiver/commit", {"session_id": "nope"})
    assert nosession.status == 409 and await nosession.json() == {"error": "no_session"}
    bad = await post(client, "/api/receiver/pair/start", {"receiver": 5})
    assert bad.status == 400
    extra = await post(client, "/api/receiver/abort", {"surprise": 1})
    assert extra.status == 400


async def test_play_now_while_setting_up_is_409(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    await post(client, "/api/receiver/discover")
    await post(client, "/api/receiver/pair/start", {"receiver": "AA:BB:CC:DD:EE:01"})
    resp = await client.post("/play-now")
    assert resp.status == 409 and await resp.json() == {"error": "receiver_not_ready"}
    resp = await client.post("/skip-today")
    assert resp.status == 409


@pytest.mark.parametrize("path,body", MUTATING)
async def test_a_cross_origin_post_is_403(aiohttp_client, rig, path, body):
    client = await client_for(aiohttp_client, rig)
    resp = await post(client, path, body, headers={"Origin": "http://evil.example"})
    assert resp.status == 403
    assert rig.pyatv.scans == [] and rig.pyatv.handlers == []


@pytest.mark.parametrize("path,body", MUTATING)
async def test_managed_mode_refuses_every_mutating_route(aiohttp_client, rig, path, body):
    client = await client_for(aiohttp_client, rig, managed=True)
    resp = await post(client, path, body)
    assert resp.status == 409 and await resp.json() == {"error": "managed_by_config"}
    assert rig.pyatv.scans == [] and rig.pyatv.handlers == []
    receiver = await (await client.get("/api/receiver")).json()
    assert receiver["managed_by_config"] is True


async def test_interfaces_shape(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    body = await (await client.get("/api/receiver/interfaces")).json()
    assert body["recommended"] == "192.168.4.15" and body["fixed"] is None
    assert body["addresses"][0] == {"ip": "192.168.4.15", "interface": "eth0", "same_network": True}


async def test_the_credentials_never_appear_in_any_response_or_log(aiohttp_client, rig, caplog):
    """The sentinel sweep (plan 6a): the whole wizard, then every read route."""
    assert rig.pyatv.credentials == SENTINEL
    bodies: list[str] = []

    async def record(resp):
        bodies.append(await resp.text())
        return resp

    with caplog.at_level(logging.DEBUG):
        client = await client_for(aiohttp_client, rig)
        await record(await post(client, "/api/receiver/discover"))
        await record(await post(client, "/api/receiver/scan", {"ip": "192.168.4.226"}))
        started = await record(await post(client, "/api/receiver/pair/start",
                                          {"receiver": "AA:BB:CC:DD:EE:01", "client_name": "HomeStage"}))
        sid = (await started.json())["session_id"]
        await record(await post(client, "/api/receiver/pair/finish", {"session_id": sid, "pin": "9999"}))
        await record(await post(client, "/api/receiver/pair/start", {"receiver": "AA:BB:CC:DD:EE:01", "session_id": sid}))
        await record(await post(client, "/api/receiver/pair/finish", {"session_id": sid, "pin": "1234"}))
        await record(await client.get("/api/receiver/interfaces"))
        await record(await client.get("/api/receiver"))
        await record(await post(client, "/api/receiver/test", {"session_id": sid, "bind_ip": "192.168.4.15"}))
        await record(await client.get("/api/receiver"))
        committed = await record(await post(client, "/api/receiver/commit", {"session_id": sid}))
        assert committed.status == 200
        await record(await client.get("/api/receiver"))
        await record(await client.get("/status"))
        await record(await post(client, "/api/receiver/abort"))
    assert all(SENTINEL not in body for body in bodies)
    assert SENTINEL not in caplog.text
    assert rig.slot.current.credentials.reveal() == SENTINEL  # it really was in play
