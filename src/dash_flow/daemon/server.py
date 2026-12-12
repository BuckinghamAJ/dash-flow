"""The `dash-flow serve` lifecycle and daemon HTTP control server."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import dash
from pydantic import ValidationError

from dash_flow.client import from_app, load_app
from dash_flow.commands import Command, CommandOutcome, SessionAction, execute
from dash_flow.daemon.client import (
    HttpDaemonConnection,
    app_file,
    log_path,
    source_fingerprint,
    state_path,
    try_connect,
    write_state,
)
from dash_flow.daemon.protocol import DaemonCommand, DaemonRequest, DaemonState, Response
from dash_flow.errors import AppLoadError
from dash_flow.layout import SessionState
from dash_flow.parse import JsonObj

logger = logging.getLogger(__name__)

DAEMON_STARTUP_TIMEOUT = 15.0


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


def serve(app_target: str, *, action: ServeAction) -> ServeResult:
    """Start, stop, or inspect the background daemon for `app_target`."""
    match action:
        case ServeAction.STOP:
            return _stop(app_target)
        case ServeAction.STATUS:
            return _status(app_target)
        case _:
            return _start(app_target)


def _start(app_target: str) -> ServeResult:
    if sys.platform == "win32":
        return ServeResult(
            exit_code=1,
            stderr=(
                "error: dash-flow serve daemon mode is only supported "
                "on POSIX systems (Linux/macOS)"
            ),
        )
    if (conn := try_connect(app_target)) is not None:
        info = conn.info
        return ServeResult(
            exit_code=0,
            stdout=(
                f"dash-flow serve already running (pid {info.pid}, "
                f"since {info.started_at:%Y-%m-%d %H:%M:%S}, port {info.port})"
            ),
        )
    load_app(app_target)
    daemon_log = log_path(app_target)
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
                    "--app-target",
                    app_target,
                    "--fd",
                    str(listener.fileno()),
                ],
                pass_fds=(listener.fileno(),),
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=log_file,
            )
    finally:
        listener.close()
    conn = _wait_for_ping(app_target, child)
    if conn is None:
        return ServeResult(
            exit_code=1,
            stderr=f"error: daemon did not start: {_tail_log(daemon_log)}",
        )
    return ServeResult(
        exit_code=0,
        stdout=f"dash-flow serve started (pid {conn.info.pid})",
    )


def _wait_for_ping(app_target: str, child: subprocess.Popen[bytes]) -> HttpDaemonConnection | None:
    deadline = time.monotonic() + DAEMON_STARTUP_TIMEOUT
    while time.monotonic() < deadline:
        if (conn := try_connect(app_target)) is not None:
            child.returncode = 0  # detached: the daemon outlives this process
            return conn
        if child.poll() is not None:
            break
        time.sleep(0.05)
    _terminate(child)
    state_path(app_target).unlink(missing_ok=True)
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


def _stop(app_target: str) -> ServeResult:
    conn = try_connect(app_target)
    if conn is None:
        return ServeResult(exit_code=1, stderr="dash-flow serve is not running")
    try:
        conn.call(DaemonRequest(command=DaemonCommand.SHUTDOWN), timeout=2.0)
    except ConnectionError:
        os.kill(conn.info.pid, signal.SIGTERM)
    deadline = time.monotonic() + 2.0
    while state_path(app_target).exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    state_path(app_target).unlink(missing_ok=True)
    return ServeResult(exit_code=0, stdout="dash-flow serve stopped")


def _status(app_target: str) -> ServeResult:
    conn = try_connect(app_target)
    if conn is None:
        return ServeResult(exit_code=1, stdout=json.dumps({"running": False}))
    return ServeResult(exit_code=0, stdout=conn.info.model_dump_json())


class _Handler(BaseHTTPRequestHandler):
    """One control request. Each server binds its own state via a subclass."""

    state: DaemonState

    def do_POST(self) -> None:
        if self.path != "/dash-flow":
            self._send(404, {"error": f"unknown path {self.path!r}"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        try:
            request = DaemonRequest.model_validate_json(self.rfile.read(length))
        except ValidationError as error:
            self._send(400, {"error": f"bad request: {str(error)[:300]}"})
            return
        self._send(200, _handle(request, self.state).model_dump(mode="json"))

    def _send(self, status: int, payload: JsonObj) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


class _ControlServer(ThreadingHTTPServer):
    """Join handler threads on close so a SHUTDOWN reply finishes before exit."""

    daemon_threads = False


def _handler_for(state: DaemonState) -> type[_Handler]:
    class BoundHandler(_Handler):
        pass

    BoundHandler.state = state
    return BoundHandler


def _server_from_fd(fd: int, state: DaemonState) -> _ControlServer:
    server = _ControlServer(("127.0.0.1", 0), _handler_for(state), bind_and_activate=False)
    server.socket.close()
    server.socket = socket.socket(fileno=fd)
    server.server_address = server.socket.getsockname()
    return server


def _handle(request: DaemonRequest, state: DaemonState) -> Response:
    with state.lock:
        reloaded = _check_fingerprint(state)
        response = _execute(request, state)
    return response.model_copy(update={"reloaded": reloaded})


def _execute(request: DaemonRequest, state: DaemonState) -> Response:
    match request.command:
        case DaemonCommand.PING:
            return Response(result=state.info().model_dump(mode="json"))
        case DaemonCommand.SHUTDOWN:
            state.stopping = True
            if state.server is not None:
                state.server.shutdown()
            return Response(result="stopped")
        case Command.SESSION:
            return _session(request, state)
        case _:
            try:
                return _run_and_record(request, state)
            except Exception as error:
                logger.exception("command %s failed", request.command)
                return Response(error=str(error), exit_code=1)


def _session(request: DaemonRequest, state: DaemonState) -> Response:
    if request.session == SessionAction.RESET:
        state.session_state = SessionState()
    return Response(result=state.session_state.to_flat_dict())


def _run_and_record(request: DaemonRequest, state: DaemonState) -> Response:
    outcome = execute(state.app_client(), request.to_command_request())
    state.session_state = _apply_outcome(state.session_state, outcome)
    return Response(result=outcome.payload, exit_code=outcome.exit_code)


def _apply_outcome(before: SessionState, outcome: CommandOutcome) -> SessionState:
    updated = before.with_changes(outcome.recorded_changes)
    for change in outcome.recorded_outputs:
        updated = updated.with_output(change.id, change.prop, change.after)
    return updated


def _check_fingerprint(state: DaemonState) -> bool:
    now = source_fingerprint(state.app_target)
    if now == state.fingerprint:
        return False
    _forget_modules(app_file(state.app_target).parent)
    dash.page_registry.clear()
    try:
        app = load_app(state.app_target)
    except Exception as error:
        logger.exception("app reload failed; keeping the previous app")
        raise AppLoadError(f"app reload failed: {error}") from error
    state.base_client = from_app(app)
    state.session_state = SessionState()
    state.fingerprint = now
    logger.info("source changed; app reloaded, session reset")
    return True


def _forget_modules(root: Path) -> None:
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        if file and Path(file).resolve().is_relative_to(root):
            sys.modules.pop(name, None)


def _serve_loop(server: ThreadingHTTPServer, state: DaemonState) -> None:
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        server.server_close()
        state_path(state.app_target).unlink(missing_ok=True)


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m dash_flow.daemon")
    parser.add_argument("--app-target", required=True)
    parser.add_argument("--fd", required=True, type=int)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Child entry point (`python -m dash_flow.daemon`)."""
    args = _parse(argv)
    try:
        app = load_app(args.app_target)
    except Exception as error:  # noqa: BLE001 - the parent reports this message
        sys.stderr.write(f"error: {error}\n")
        return 1
    state = DaemonState(
        lock=threading.Lock(),
        app_target=args.app_target,
        base_client=from_app(app),
        session_state=SessionState(),
        started_at=datetime.now(UTC),
        fingerprint=source_fingerprint(args.app_target),
    )
    server = _server_from_fd(args.fd, state)
    state.server = server
    write_state(state.info())
    _serve_loop(server, state)
    return 0
