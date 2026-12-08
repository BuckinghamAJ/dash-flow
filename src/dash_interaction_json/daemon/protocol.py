"""The control protocol between `dij` commands and the daemon."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from dash_interaction_json.load import HttpResult
from dash_interaction_json.models import JsonValue

CALL_TIMEOUT = 300.0


class Command(StrEnum):
    PAGES = "pages"
    SNAPSHOT = "snapshot"
    CALLBACKS = "callbacks"
    INVOKE = "invoke"
    SET = "set"
    EXPLORE = "explore"
    HEALTH = "health"
    SESSION = "session"
    SERVE = "serve"
    PING = "ping"
    SHUTDOWN = "shutdown"


class SessionAction(StrEnum):
    SHOW = "show"
    RESET = "reset"


class Request(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    command: Command
    path: str = "/"
    output: str | None = None
    set_specs: tuple[str, ...] = ()
    spec: str | None = None
    fmt: Literal["tree", "flat"] = "tree"
    frontend: bool = False
    session: SessionAction = SessionAction.SHOW


class Response(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    result: JsonValue = None
    error: str | None = None
    exit_code: int = 0
    reloaded: bool = False


class DaemonInfo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    app_spec: str
    pid: int
    port: int
    started_at: datetime
    fingerprint: str


class DaemonConnection(Protocol):
    @property
    def info(self) -> DaemonInfo: ...

    def call(self, request: Request, *, timeout: float = CALL_TIMEOUT) -> Response: ...

    def post(self, data: bytes, *, timeout: float = CALL_TIMEOUT) -> HttpResult: ...
