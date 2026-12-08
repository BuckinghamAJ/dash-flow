"""Pure command execution layer shared by the CLI and the daemon."""

from __future__ import annotations

from dataclasses import dataclass

from dash_interaction_json import callbacks as callback_graph
from dash_interaction_json import invoke as invocations
from dash_interaction_json import layout as layout_views
from dash_interaction_json.daemon.protocol import Command, Request
from dash_interaction_json.errors import DaemonError, ParseError
from dash_interaction_json.health import has_failures, run_checks
from dash_interaction_json.invoke import InputSetting, OutputChange
from dash_interaction_json.load import AppSession
from dash_interaction_json.models import JsonValue


@dataclass(frozen=True, slots=True)
class CommandOutcome:
    """Structured result of running one command against an AppSession."""

    payload: JsonValue
    exit_code: int = 0
    recorded_settings: tuple[InputSetting, ...] = ()
    recorded_outputs: tuple[OutputChange, ...] = ()


def execute(app_session: AppSession, request: Request) -> CommandOutcome:
    """Run a validated Request against an AppSession and return its outcome."""
    match request.command:
        case Command.PAGES:
            return CommandOutcome(payload=[page.path for page in app_session.pages()])
        case Command.SNAPSHOT:
            return _execute_snapshot(app_session, request)
        case Command.CALLBACKS:
            return CommandOutcome(
                payload=[summary.to_json() for summary in callback_graph.callback_map(app_session)]
            )
        case Command.INVOKE:
            return _execute_invoke(app_session, request)
        case Command.SET:
            return _execute_set(app_session, request)
        case Command.EXPLORE:
            return _execute_explore(app_session, request)
        case Command.HEALTH:
            return _execute_health(app_session)
        case Command.SESSION:
            raise DaemonError("session needs a running daemon; start one with `dij serve`")
        case _:
            raise ParseError(f"unsupported command: {request.command}")


def _execute_snapshot(app_session: AppSession, request: Request) -> CommandOutcome:
    deps = app_session.dependencies()
    tree = layout_views.fill_defaults(app_session.page_layout(request.path), deps)
    view = layout_views.snapshot(tree, deps, request.fmt, frontend=request.frontend)
    if isinstance(view, layout_views.NodeView):
        return CommandOutcome(payload=view.to_json())
    return CommandOutcome(payload=[row.to_json() for row in view])


def _execute_invoke(app_session: AppSession, request: Request) -> CommandOutcome:
    if request.output is None:
        raise ParseError("invoke requires --output")
    settings = invocations.parse_set_specs(list(request.set_specs))
    response = invocations.invoke(app_session, request.output, settings)
    return CommandOutcome(payload=response.outputs, recorded_settings=settings)


def _execute_set(app_session: AppSession, request: Request) -> CommandOutcome:
    if request.spec is None:
        raise ParseError("set requires id.prop=value")
    (setting,) = invocations.parse_set_specs([request.spec])
    result = invocations.apply_set(app_session, request.spec)
    return CommandOutcome(
        payload=result.to_json(),
        recorded_settings=(setting,),
        recorded_outputs=result.outputs,
    )


def _execute_explore(app_session: AppSession, request: Request) -> CommandOutcome:
    if request.spec is None:
        raise ParseError("explore requires id.prop")
    results = invocations.explore(app_session, request.spec)
    return CommandOutcome(payload=[result.to_json() for result in results])


def _execute_health(app_session: AppSession) -> CommandOutcome:
    checks = run_checks(app_session)
    ok = not has_failures(checks)
    return CommandOutcome(
        payload={
            "ok": ok,
            "checks": [check.to_json() for check in checks],
        },
        exit_code=0 if ok else 1,
    )
