"""Control API with a fake DirectorControl."""

from datetime import datetime, timezone

import pytest

from director.api import STATUS_FIELDS, build_api_app

T = datetime(2026, 6, 21, 23, 45, tzinfo=timezone.utc)


class FakeControl:
    def __init__(self, state: str = "playing") -> None:
        self.calls: list[str] = []
        self.sources: list[str | None] = []
        self.durations: list[int | None] = []
        self.state = state
        self.play_error: str | None = None

    def status(self) -> dict:
        return {
            "state": self.state,
            "current_window": {"start": T, "end": T},
            "next_window": {"start": T, "end": T},
            "last_end_reason": "receiver_stopped",
            "retry_attempt": 0,
            "backoff_until": T,
            "error": None,
            "credentials": "SENTINEL-SHOULD-NOT-LEAK",
            "internal_debug": {"x": 1},
        }

    async def play_now(self, source_id: str | None = None, duration_min: int | None = None) -> None:
        from director.settings import NoSource, UnknownSource

        if self.play_error == "unknown":
            raise UnknownSource(source_id)
        if self.play_error == "none":
            raise NoSource("no source")
        self.calls.append("play_now")
        self.sources.append(source_id)
        self.durations.append(duration_min)

    async def stop(self) -> None:
        self.calls.append("stop")

    async def skip_today(self) -> None:
        self.calls.append("skip_today")

    async def resume(self) -> None:
        self.calls.append("resume")


@pytest.fixture
def control():
    return FakeControl()


@pytest.fixture
async def client(aiohttp_client, control):
    return await aiohttp_client(build_api_app(control))


@pytest.mark.parametrize(
    "path, method", [("/play-now", "play_now"), ("/stop", "stop"), ("/skip-today", "skip_today")]
)
async def test_post_routes_call_control_and_return_status(client, control, path, method):
    resp = await client.post(path)
    assert resp.status == 200
    body = await resp.json()
    assert control.calls == [method]
    assert body["ok"] is True
    assert set(body["status"]) == set(STATUS_FIELDS)


async def test_status_serializes_only_whitelisted_fields(client):
    resp = await client.get("/status")
    assert resp.status == 200
    body = await resp.json()
    assert set(body) == set(STATUS_FIELDS)
    assert body["backoff_until"] == T.isoformat()
    assert body["current_window"] == {"start": T.isoformat(), "end": T.isoformat()}
    assert "SENTINEL" not in await resp.text()


@pytest.mark.parametrize(
    "method, path",
    [("GET", "/play-now"), ("GET", "/stop"), ("GET", "/skip-today"), ("POST", "/status"), ("POST", "/healthz")],
)
async def test_wrong_method_is_405(client, method, path):
    assert (await client.request(method, path)).status == 405


async def test_healthz_is_200_even_when_halted(aiohttp_client):
    client = await aiohttp_client(build_api_app(FakeControl(state="halted")))
    resp = await client.get("/healthz")
    assert resp.status == 200
    assert await resp.json() == {"ok": True}


async def test_unknown_route_is_404(client):
    assert (await client.get("/admin")).status == 404
