"""The CLI side: find the daemon for an app and talk to it over HTTP."""

from __future__ import annotations

from dataclasses import dataclass
from urllib import error as url_error
from urllib import request as url_request

from dash_flow.config import Config
from dash_flow.daemon.discovery import state_path
from dash_flow.daemon.protocol import (
    Command,
    DaemonConnection,
    DaemonInfo,
    Request,
    Response,
)
from dash_flow.errors import DaemonError
from dash_flow.load import HttpResult

PING_TIMEOUT = 0.5


@dataclass(frozen=True, slots=True)
class HttpDaemonConnection:
    """JSON over HTTP to 127.0.0.1."""

    info: DaemonInfo

    def call(self, request: Request, *, timeout: float | None = None) -> Response:
        raw = self.post(request.model_dump_json().encode(), timeout=timeout)
        if raw.status_code != 200:
            detail = raw.data.decode(errors="replace")[:300]
            raise DaemonError(f"daemon returned {raw.status_code}: {detail}")
        return Response.model_validate_json(raw.data)

    def post(self, data: bytes, *, timeout: float | None = None) -> HttpResult:
        effective_timeout = timeout if timeout is not None else Config.load().daemon_call_timeout
        request = url_request.Request(
            f"http://127.0.0.1:{self.info.port}/dash-flow",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with url_request.urlopen(request, timeout=effective_timeout) as response:
                return HttpResult(response.status, response.read())
        except url_error.HTTPError as error:
            return HttpResult(error.code, error.read())
        except (url_error.URLError, TimeoutError, OSError) as error:
            raise ConnectionError(
                f"daemon on port {self.info.port} is not reachable: {error}"
            ) from error


def try_connect(app_spec: str) -> DaemonConnection | None:
    """The live daemon for this app, or None (stale state files are removed)."""
    path = state_path(app_spec)
    try:
        info = DaemonInfo.model_validate_json(path.read_text())
    except (OSError, ValueError):
        path.unlink(missing_ok=True)
        return None
    if info.app_spec != app_spec:
        path.unlink(missing_ok=True)
        return None
    conn = HttpDaemonConnection(info)
    try:
        pong = conn.call(Request(command=Command.PING), timeout=PING_TIMEOUT)
    except ConnectionError:
        path.unlink(missing_ok=True)
        return None
    if pong.error is not None:
        path.unlink(missing_ok=True)
        return None
    return conn
