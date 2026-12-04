"""The `dij serve` command: start, stop, and inspect the daemon."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from enum import StrEnum

from ..load import load_app
from .client import try_connect
from .discovery import state_path
from .protocol import Command, DaemonConnection, Request


class ServeAction(StrEnum):
    START = "start"
    STATUS = "status"
    STOP = "stop"


def serve(app_spec: str, *, action: ServeAction) -> int:
    match action:
        case ServeAction.STOP:
            return _stop(app_spec)
        case ServeAction.STATUS:
            return _status(app_spec)
        case _:
            return _start(app_spec)


def _start(app_spec: str) -> int:
    if (conn := try_connect(app_spec)) is not None:
        info = conn.info
        print(
            f"dij serve already running (pid {info.pid}, "
            f"since {info.started_at:%Y-%m-%d %H:%M:%S}, port {info.port})"
        )
        return 0
    load_app(app_spec)  # fail fast with the same error message as today
    listener = socket.create_server(("127.0.0.1", 0))
    try:
        child = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "dash_interaction_json.daemon",
                "--app-spec",
                app_spec,
                "--fd",
                str(listener.fileno()),
            ],
            pass_fds=(listener.fileno(),),
            start_new_session=True,
            stderr=subprocess.PIPE,
        )
    finally:
        listener.close()  # the child holds its inherited copy
    conn = _wait_for_ping(app_spec, child)
    if conn is None:
        return 1
    print(f"dij serve started (pid {conn.info.pid}) — commands now auto-attach")
    return 0


def _wait_for_ping(
    app_spec: str, child: subprocess.Popen[bytes]
) -> DaemonConnection | None:
    """Poll until the child is serving; the state file appears only then."""
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if (conn := try_connect(app_spec)) is not None:
            child.returncode = 0  # detached: the daemon outlives this process
            return conn
        if child.poll() is not None:
            break
        time.sleep(0.05)
    _terminate(child)
    state_path(app_spec).unlink(missing_ok=True)
    print(f"error: daemon did not start: {_child_error(child)}", file=sys.stderr)
    return None


def _terminate(child: subprocess.Popen[bytes]) -> None:
    child.terminate()
    try:
        child.communicate(timeout=2)
    except subprocess.TimeoutExpired:
        child.kill()
        child.communicate()


def _child_error(child: subprocess.Popen[bytes]) -> str:
    _, err = child.communicate()
    return (err or b"").decode(errors="replace").strip()[-500:]


def _stop(app_spec: str) -> int:
    conn = try_connect(app_spec)
    if conn is None:
        print("dij serve is not running", file=sys.stderr)
        return 1
    try:
        conn.call(Request(command=Command.SHUTDOWN), timeout=2.0)
    except ConnectionError:
        os.kill(conn.info.pid, signal.SIGTERM)  # hung daemon
    deadline = time.monotonic() + 2.0
    while state_path(app_spec).exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    state_path(app_spec).unlink(missing_ok=True)
    print("dij serve stopped")
    return 0


def _status(app_spec: str) -> int:
    conn = try_connect(app_spec)
    if conn is None:
        print(json.dumps({"running": False}))
        return 1
    print(conn.info.model_dump_json())
    return 0
