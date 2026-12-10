"""The `dash-flow serve` command: start, stop, and inspect the daemon."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from dash_flow.config import Config
from dash_flow.daemon.client import try_connect
from dash_flow.daemon.discovery import log_path, state_path
from dash_flow.daemon.protocol import Command, DaemonConnection, Request
from dash_flow.load import load_app


class ServeAction(StrEnum):
    START = "start"
    STATUS = "status"
    STOP = "stop"


@dataclass(frozen=True, slots=True)
class ServeResult:
    """Structured outcome of `dash-flow serve`, formatted and printed by the CLI."""

    exit_code: int
    stdout: str | None = None
    stderr: str | None = None


def serve(app_spec: str, *, action: ServeAction) -> ServeResult:
    match action:
        case ServeAction.STOP:
            return _stop(app_spec)
        case ServeAction.STATUS:
            return _status(app_spec)
        case _:
            return _start(app_spec)


def _start(app_spec: str) -> ServeResult:
    if sys.platform == "win32":
        return ServeResult(
            exit_code=1,
            stderr=(
                "error: dash-flow serve daemon mode is only supported "
                "on POSIX systems (Linux/macOS)"
            ),
        )
    if (conn := try_connect(app_spec)) is not None:
        info = conn.info
        return ServeResult(
            exit_code=0,
            stdout=(
                f"dash-flow serve already running (pid {info.pid}, "
                f"since {info.started_at:%Y-%m-%d %H:%M:%S}, port {info.port})"
            ),
        )
    load_app(app_spec)  # fail fast with the same error message as today
    daemon_log = log_path(app_spec)
    listener = socket.create_server(("127.0.0.1", 0))
    try:
        # Redirect child stderr to a log file rather than PIPE so a detached
        # daemon never deadlocks when the pipe buffer fills.
        with daemon_log.open("wb") as log_file:
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "dash_flow.daemon",
                    "--app-spec",
                    app_spec,
                    "--fd",
                    str(listener.fileno()),
                ],
                pass_fds=(listener.fileno(),),
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=log_file,
            )
    finally:
        listener.close()  # the child holds its inherited copy
    conn = _wait_for_ping(app_spec, child)
    if conn is None:
        return ServeResult(
            exit_code=1,
            stderr=f"error: daemon did not start: {_tail_log(daemon_log)}",
        )
    return ServeResult(
        exit_code=0,
        stdout=f"dash-flow serve started (pid {conn.info.pid})",
    )


def _wait_for_ping(app_spec: str, child: subprocess.Popen[bytes]) -> DaemonConnection | None:
    """Poll until the child is serving; the state file appears only then."""
    deadline = time.monotonic() + Config.load().daemon_startup_timeout
    while time.monotonic() < deadline:
        if (conn := try_connect(app_spec)) is not None:
            child.returncode = 0  # detached: the daemon outlives this process
            return conn
        if child.poll() is not None:
            break
        time.sleep(0.05)
    _terminate(child)
    state_path(app_spec).unlink(missing_ok=True)
    return None


def _terminate(child: subprocess.Popen[bytes]) -> None:
    child.terminate()
    try:
        child.wait(timeout=2)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


def _tail_log(path: Path) -> str:
    try:
        return path.read_bytes().decode(errors="replace").strip()[-500:]
    except OSError:
        return ""


def _stop(app_spec: str) -> ServeResult:
    conn = try_connect(app_spec)
    if conn is None:
        return ServeResult(exit_code=1, stderr="dash-flow serve is not running")
    try:
        conn.call(Request(command=Command.SHUTDOWN), timeout=2.0)
    except ConnectionError:
        os.kill(conn.info.pid, signal.SIGTERM)  # hung daemon
    deadline = time.monotonic() + 2.0
    while state_path(app_spec).exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    state_path(app_spec).unlink(missing_ok=True)
    return ServeResult(exit_code=0, stdout="dash-flow serve stopped")


def _status(app_spec: str) -> ServeResult:
    conn = try_connect(app_spec)
    if conn is None:
        return ServeResult(exit_code=1, stdout=json.dumps({"running": False}))
    return ServeResult(exit_code=0, stdout=conn.info.model_dump_json())
