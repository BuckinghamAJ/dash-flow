"""Wire protocol and runtime state for the `dash-flow serve` daemon."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from http.server import ThreadingHTTPServer

from pydantic import BaseModel, ConfigDict

from dash_flow.client import AppClient
from dash_flow.commands import Command, Request, SessionAction
from dash_flow.layout import SessionState
from dash_flow.parse import JsonValue


class DaemonCommand(StrEnum):
    PING = "ping"
    SHUTDOWN = "shutdown"


class DaemonRequest(BaseModel):
    """Control request sent from CLI to the running daemon."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    command: Command | DaemonCommand
    path: str = "/"
    output: str | None = None
    prop_assignments: tuple[str, ...] = ()
    prop_arg: str | None = None
    frontend: bool = False
    strict: bool = False
    session: SessionAction = SessionAction.SHOW

    @staticmethod
    def from_request(request: Request) -> DaemonRequest:
        return DaemonRequest(
            command=request.command,
            path=request.path,
            output=request.output,
            prop_assignments=request.prop_assignments,
            prop_arg=request.prop_arg,
            frontend=request.frontend,
            strict=request.strict,
            session=request.session,
        )

    def to_command_request(self) -> Request:
        return Request(
            command=Command(self.command),
            path=self.path,
            output=self.output,
            prop_assignments=self.prop_assignments,
            prop_arg=self.prop_arg,
            frontend=self.frontend,
            strict=self.strict,
            session=self.session,
        )


class Response(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    result: JsonValue = None
    error: str | None = None
    exit_code: int = 0
    reloaded: bool = False


class DaemonInfo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    app_target: str
    pid: int
    port: int
    started_at: datetime
    fingerprint: str


@dataclass(slots=True)
class DaemonState:
    """Deliberately mutable: the one place in dash-flow that owns state over time."""

    lock: threading.Lock
    app_target: str
    base_client: AppClient
    session_state: SessionState
    started_at: datetime
    fingerprint: str
    server: ThreadingHTTPServer | None = None
    stopping: bool = False

    def app_client(self) -> AppClient:
        return self.base_client.with_state(self.session_state)

    def info(self) -> DaemonInfo:
        port = self.server.server_address[1] if self.server else 0
        return DaemonInfo(
            app_target=self.app_target,
            pid=os.getpid(),
            port=port,
            started_at=self.started_at,
            fingerprint=self.fingerprint,
        )
