"""The daemon process: one warm app, one session, one control endpoint."""

from __future__ import annotations

import argparse
import io
import json
import logging
import socket
import sys
import threading
from contextlib import redirect_stdout
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast

import dash
from pydantic import ValidationError

from ..invoke import parse_set_specs
from ..load import _TestTransport, load_app
from ..models import JsonValue
from .discovery import _app_file, source_fingerprint, state_path, write_state
from .protocol import Command, Request, Response, SessionAction
from .state import DaemonState, SessionState

logger = logging.getLogger(__name__)


class _Handler(BaseHTTPRequestHandler):
    """One control request. Each server binds its own state via a subclass."""

    state: DaemonState

    def do_POST(self) -> None:
        if self.path != "/dij":
            self._send(404, {"error": f"unknown path {self.path!r}"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        try:
            request = Request.model_validate_json(self.rfile.read(length))
        except ValidationError as error:
            self._send(400, {"error": f"bad request: {str(error)[:300]}"})
            return
        self._send(200, _handle(request, self.state).model_dump(mode="json"))

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


class _ControlServer(ThreadingHTTPServer):
    """Never drop a response: join handler threads on close, so a SHUTDOWN
    reply is fully written before the daemon process exits."""

    daemon_threads = False


def _handler_for(state: DaemonState) -> type[_Handler]:
    class BoundHandler(_Handler):
        pass

    BoundHandler.state = state
    return BoundHandler


def _server_from_fd(fd: int, state: DaemonState) -> _ControlServer:
    """Adopt the listening socket `dij serve` bound in the parent process."""
    server = _ControlServer(
        ("127.0.0.1", 0), _handler_for(state), bind_and_activate=False
    )
    server.socket.close()
    server.socket = socket.socket(fileno=fd)
    server.server_address = server.socket.getsockname()
    return server


def _handle(request: Request, state: DaemonState) -> Response:
    """Every command runs under the lock, after the staleness health check."""
    with state.lock:
        reloaded = _check_fingerprint(state)
        response = _execute(request, state)
    return response.model_copy(update={"reloaded": reloaded})


def _execute(request: Request, state: DaemonState) -> Response:
    match request.command:
        case Command.PING:
            return Response(result=state.info().model_dump(mode="json"))
        case Command.SHUTDOWN:
            state.stopping = True
            if state.server is not None:
                state.server.shutdown()
            return Response(result="stopped")
        case Command.SESSION:
            return _session(request, state)
        case _:
            try:
                return _run_and_record(request, state)
            except Exception as error:  # noqa: BLE001 - the daemon must survive any command failure
                logger.exception("command %s failed", request.command)
                return Response(error=str(error), exit_code=1)


def _session(request: Request, state: DaemonState) -> Response:
    if request.session == SessionAction.RESET:
        state.session_state = SessionState()
    return Response(result=dict(state.session_state.values))


def _run_and_record(request: Request, state: DaemonState) -> Response:
    from .. import cli

    out = io.StringIO()
    with redirect_stdout(out):
        result = cli._run(state.app_session(), _namespace(request))
    code = result if isinstance(result, int) else 0
    state.session_state = _record(request, state.session_state, result)
    if request.command == Command.HEALTH:
        return Response(result=out.getvalue(), exit_code=code)
    return Response(result=result, exit_code=code)


def _record(request: Request, before: SessionState, result: JsonValue | int) -> SessionState:
    """Only `set` (input + outputs) and `invoke --set` move the session;
    explore is side-effect free by design."""
    if request.command == Command.SET and request.spec is not None and isinstance(result, dict):
        updated = before.with_settings(parse_set_specs([request.spec]))
        outputs = result.get("outputs")
        if isinstance(outputs, list):
            for change in outputs:
                if isinstance(change, dict):
                    updated = updated.with_output(
                        cast("str", change.get("id")),
                        cast("str", change.get("prop")),
                        change.get("after"),
                    )
        return updated
    if request.command == Command.INVOKE and request.set_specs:
        return before.with_settings(parse_set_specs(list(request.set_specs)))
    return before


def _namespace(request: Request) -> argparse.Namespace:
    """The argparse.Namespace cli._run already reads."""
    from .. import cli

    return argparse.Namespace(
        command=cli.Command(request.command.value),
        path=request.path,
        format=request.fmt,
        frontend=request.frontend,
        output=request.output,
        set_specs=list(request.set_specs),
        spec=request.spec,
    )


def _check_fingerprint(state: DaemonState) -> bool:
    """The staleness health check: reload in place and reset the session when
    the app's source moved on."""
    now = source_fingerprint(state.app_spec)
    if now == state.fingerprint:
        return False
    _forget_modules(_app_file(state.app_spec).parent)
    dash.page_registry.clear()
    try:
        app = load_app(state.app_spec)
    except Exception as error:
        logger.exception("app reload failed; keeping the previous app")
        raise RuntimeError(f"app reload failed: {error}") from error
    state.app = app
    state.client = _TestTransport(app.server.test_client())
    state.session_state = SessionState()
    state.fingerprint = now
    logger.info("source changed; app reloaded, session reset")
    return True


def _forget_modules(root: Path) -> None:
    """Drop the user's modules from sys.modules so load_app re-imports fresh."""
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        if file and Path(file).resolve().is_relative_to(root):
            sys.modules.pop(name, None)


def _serve_loop(server: ThreadingHTTPServer, state: DaemonState) -> None:
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        server.server_close()
        state_path(state.app_spec).unlink(missing_ok=True)


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m dash_interaction_json.daemon")
    parser.add_argument("--app-spec", required=True)
    parser.add_argument("--fd", required=True, type=int)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Child entry point (`python -m dash_interaction_json.daemon`)."""
    args = _parse(argv)
    try:
        app = load_app(args.app_spec)
    except Exception as error:  # noqa: BLE001 - the parent reports this message
        print(f"error: {error}", file=sys.stderr)
        return 1
    state = DaemonState(
        lock=threading.Lock(),
        app_spec=args.app_spec,
        app=app,
        client=_TestTransport(app.server.test_client()),
        session_state=SessionState(),
        started_at=datetime.now(UTC),
        fingerprint=source_fingerprint(args.app_spec),
    )
    server = _server_from_fd(args.fd, state)
    state.server = server
    write_state(state.info())  # discovery only works once the child is serving
    _serve_loop(server, state)
    return 0
