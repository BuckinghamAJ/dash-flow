"""Pure command execution layer shared by the CLI and the daemon."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from dash_flow.client import AppClient
from dash_flow.engine import OutputChange, apply_change, explore, invoke
from dash_flow.errors import DaemonError, ParseError
from dash_flow.inspect import callback_map, has_failures, run_checks
from dash_flow.layout import fill_n_clicks, snapshot
from dash_flow.parse import JsonValue, PropChange, parse_prop_assignments


class Command(StrEnum):
    PAGES = "pages"
    SNAPSHOT = "snapshot"
    CALLBACKS = "callbacks"
    INVOKE = "invoke"
    SET = "set"
    EXPLORE = "explore"
    HEALTH = "health"
    SESSION = "session"


class SessionAction(StrEnum):
    SHOW = "show"
    RESET = "reset"


class Request(BaseModel):
    """Validated command request executed against an `AppClient`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    command: Command
    path: str = "/"
    output: str | None = None
    prop_assignments: tuple[str, ...] = ()
    prop_arg: str | None = None
    frontend: bool = False
    strict: bool = False
    session: SessionAction = SessionAction.SHOW


@dataclass(frozen=True, slots=True)
class CommandOutcome:
    """Structured result of running one command against an `AppClient`."""

    payload: JsonValue
    exit_code: int = 0
    recorded_changes: tuple[PropChange, ...] = ()
    recorded_outputs: tuple[OutputChange, ...] = ()


def execute(client: AppClient, request: Request) -> CommandOutcome:
    """Run a validated `Request` against an `AppClient` and return its outcome."""
    match request.command:
        case Command.PAGES:
            return CommandOutcome(payload=[page.path for page in client.pages()])
        case Command.SNAPSHOT:
            return _execute_snapshot(client, request)
        case Command.CALLBACKS:
            return CommandOutcome(payload=[summary.to_json() for summary in callback_map(client)])
        case Command.INVOKE:
            return _execute_invoke(client, request)
        case Command.SET:
            return _execute_set(client, request)
        case Command.EXPLORE:
            return _execute_explore(client, request)
        case Command.HEALTH:
            return _execute_health(client, strict=request.strict)
        case Command.SESSION:
            raise DaemonError("session needs a running daemon; start one with `dash-flow serve`")
        case _:
            raise ParseError(f"unsupported command: {request.command}")


def _execute_snapshot(client: AppClient, request: Request) -> CommandOutcome:
    callbacks = client.callbacks()
    tree = fill_n_clicks(client.page_layout(request.path), callbacks)
    view = snapshot(tree, callbacks, frontend=request.frontend)
    return CommandOutcome(payload=view.to_json())


def _execute_invoke(client: AppClient, request: Request) -> CommandOutcome:
    if request.output is None:
        raise ParseError("invoke requires --output")
    changes = parse_prop_assignments(request.prop_assignments)
    response = invoke(client, request.output, changes)
    return CommandOutcome(payload=response.outputs, recorded_changes=changes)


def _execute_set(client: AppClient, request: Request) -> CommandOutcome:
    if request.prop_arg is None:
        raise ParseError("set requires id.prop=value")
    (change,) = parse_prop_assignments((request.prop_arg,))
    result = apply_change(client, change)
    return CommandOutcome(
        payload=result.to_json(),
        recorded_changes=(change,),
        recorded_outputs=result.outputs,
    )


def _execute_explore(client: AppClient, request: Request) -> CommandOutcome:
    if request.prop_arg is None:
        raise ParseError("explore requires id.prop")
    results = explore(client, request.prop_arg)
    return CommandOutcome(payload=[result.to_json() for result in results])


def _execute_health(client: AppClient, *, strict: bool = False) -> CommandOutcome:
    checks = run_checks(client)
    ok = not has_failures(checks, strict=strict)
    return CommandOutcome(
        payload={
            "ok": ok,
            "checks": [check.to_json() for check in checks],
        },
        exit_code=0 if ok else 1,
    )
