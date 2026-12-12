"""Daemon discovery, source fingerprinting, and HTTP control client."""

from __future__ import annotations

import getpass
import hashlib
import importlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import gettempdir
from urllib import error as url_error
from urllib import request as url_request

from dash_flow.client import HttpResult
from dash_flow.config import Config
from dash_flow.daemon.protocol import DaemonCommand, DaemonInfo, DaemonRequest, Response
from dash_flow.errors import AppLoadError, DaemonError

DAEMON_CALL_TIMEOUT = 300.0
PING_TIMEOUT = 0.5


def _user_tag() -> str:
    if sys.platform == "win32":
        return getpass.getuser()
    return str(os.getuid())


def state_dir() -> Path:
    """`$XDG_RUNTIME_DIR/dash-flow` if set, else `<tempdir>/dash-flow-<user>`."""
    runtime = Config.load().xdg_runtime_dir
    base = (
        runtime / "dash-flow"
        if runtime is not None
        else Path(gettempdir()) / f"dash-flow-{_user_tag()}"
    )
    base.mkdir(parents=True, exist_ok=True)
    return base


def state_path(app_target: str) -> Path:
    name = hashlib.blake2b(app_target.encode(), digest_size=6).hexdigest()
    return state_dir() / f"{name}.json"


def log_path(app_target: str) -> Path:
    """Stderr log file for a daemon process, alongside its state file."""
    return state_path(app_target).with_suffix(".log")


def write_state(info: DaemonInfo) -> None:
    path = state_path(info.app_target)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(info.model_dump_json())
    tmp.replace(path)


def app_file(app_target: str) -> Path:
    """The file an `app_target` points at, mirroring `load_app`'s resolution."""
    if ":" in app_target:
        module_name = app_target.rpartition(":")[0]
        candidate = Path(*module_name.split(".")).with_suffix(".py")
        if not candidate.is_file():
            module = importlib.import_module(module_name)
            if module.__file__ is None:
                raise AppLoadError(f"cannot locate the source of {app_target}")
            return Path(module.__file__).resolve()
        return candidate.resolve()
    path = Path(app_target)
    if path.suffix != ".py":
        path = path.with_suffix(".py")
    if not path.is_file():
        raise AppLoadError(f"cannot locate the source of {app_target}: {path}")
    return path.resolve()


def source_fingerprint(app_target: str) -> str:
    """Plain stat text for the app file and every `.py` under its directory."""
    root = app_file(app_target).parent
    lines = sorted(
        f"{p.relative_to(root)} {p.stat().st_mtime_ns} {p.stat().st_size}"
        for p in root.rglob("*.py")
    )
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class HttpDaemonConnection:
    """JSON over HTTP to `127.0.0.1`."""

    info: DaemonInfo

    def call(self, request: DaemonRequest, *, timeout: float | None = None) -> Response:
        raw = self.post(request.model_dump_json().encode(), timeout=timeout)
        if raw.status_code != 200:
            detail = raw.data.decode(errors="replace")[:300]
            raise DaemonError(f"daemon returned {raw.status_code}: {detail}")
        return Response.model_validate_json(raw.data)

    def post(self, data: bytes, *, timeout: float | None = None) -> HttpResult:
        effective_timeout = timeout if timeout is not None else DAEMON_CALL_TIMEOUT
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


def try_connect(app_target: str) -> HttpDaemonConnection | None:
    """The live daemon for `app_target`, or None (stale state files are removed)."""
    path = state_path(app_target)
    try:
        info = DaemonInfo.model_validate_json(path.read_text())
    except (OSError, ValueError):
        path.unlink(missing_ok=True)
        return None
    if info.app_target != app_target:
        path.unlink(missing_ok=True)
        return None
    conn = HttpDaemonConnection(info)
    try:
        pong = conn.call(DaemonRequest(command=DaemonCommand.PING), timeout=PING_TIMEOUT)
    except ConnectionError:
        path.unlink(missing_ok=True)
        return None
    if pong.error is not None:
        path.unlink(missing_ok=True)
        return None
    return conn
