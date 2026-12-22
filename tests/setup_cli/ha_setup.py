"""What the `ha check` and `calendars` tests share: a config on disk and real sockets to loopback fakes."""

from pathlib import Path

import aiohttp
import yaml

from tests.fake_ha import TOKEN
from tests.test_config import VALID

ENVIRON = {"HOMEVIEW_HA_TOKEN": TOKEN}


def write_config(directory: Path, ha_url: str | None, api_port: int = 1) -> None:
    """`config/director.yaml` under `directory` (the test's cwd); no `ha` block when ha_url is None."""
    ha = {} if ha_url is None else {"ha": {"url": ha_url}}
    path = directory / "config" / "director.yaml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(yaml.safe_dump({**VALID, "api": {"bind_ip": "127.0.0.1", "port": api_port}, **ha}))


async def refused(_url: str):
    raise aiohttp.ClientConnectionError("refused")
