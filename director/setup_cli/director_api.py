"""`setup`'s client for the running director's HTTP API (pairing and settings live in that process).

Failing to talk to the director at all raises; every other reply, 4xx included, is returned for the
command to map onto its own codes and fixes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import aiohttp

from director.config import Config
from director.setup_cli.deps import Http
from director.setup_cli.result import UnreachableError, UserError


@dataclass(frozen=True)
class ApiResponse:
    status: int
    body: Any  # the decoded JSON; None when the reply had no body


class DirectorApi:
    def __init__(self, cfg: Config, http: Http) -> None:
        host = cfg.api.bind_ip
        self._netloc = f"{f'[{host}]' if ':' in host else host}:{cfg.api.port}"
        self._http = http

    @property
    def base_url(self) -> str:
        return f"http://{self._netloc}"

    async def request(self, method: str, path: str, *, json: Any = None) -> ApiResponse:
        """Send one request; `path` starts with `/`.

        Raises UnreachableError when nothing (or something other than the director) answers, and
        UserError when the director refuses this address as a Host.
        """
        try:
            async with self._http.request(method, self.base_url + path, json=json) as response:
                status = response.status
                body = await response.json(content_type=None)
        except (aiohttp.ClientError, OSError, TimeoutError) as exc:
            raise UnreachableError(
                "director_unreachable", f"no answer from the director at {self.base_url} ({type(exc).__name__})",
                "start the director first, then run this step again") from None
        except ValueError:  # not JSON
            raise UnreachableError(
                "unexpected_director_reply", f"{self.base_url}{path} did not answer with JSON",
                "check that api.port is the running HomeStage director's and that it is up to date") from None
        if status == 403 and isinstance(body, dict) and body.get("error") == "forbidden_host":
            raise UserError(
                "forbidden_host", f"the director does not answer to the host {self._netloc}",
                f"add \"{self._netloc}\" to allowed_hosts in the director config, then restart the director")
        return ApiResponse(status, body)
