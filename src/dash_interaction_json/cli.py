"""The `dij` command: point it at a Dash app, get JSON back."""

from __future__ import annotations

import argparse
import json
import os
import sys
from enum import StrEnum
from pathlib import Path
from typing import Protocol, cast

from . import callbacks as callback_graph
from . import invoke as invocations
from . import layout as layout_views
from . import load
from .daemon.protocol import DaemonConnection, Request
from .daemon.serve import ServeAction
from .health import has_failures, run_checks
from .models import JsonObj, JsonValue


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


class _Args(Protocol):
    app: str | None
    url: str | None
    command: Command


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    return _dispatch(args)


def _parse(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="dij",
        description="Inspect a Dash app headlessly: pages, UI, callbacks, health.",
    )
    parser.add_argument(
        "--app",
        default=None,
        metavar="MODULE:VAR",
        help="app to load, e.g. examples.app:app (default: ./app.py, variable 'app')",
    )
    parser.add_argument(
        "--url",
        default=None,
        metavar="URL",
        help="attach to a running Dash server, e.g. http://localhost:8050 (or set DIJ_URL)",
    )
    _add_subparsers(parser)

    args = parser.parse_args(argv)
    args.command = Command(args.command)
    return args


def _add_subparsers(parser: argparse.ArgumentParser) -> None:
    # Same flags accepted after the subcommand; SUPPRESS keeps the main
    # parser's values when the subcommand form is not used.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--app", default=argparse.SUPPRESS, metavar="MODULE:VAR")
    common.add_argument("--url", default=argparse.SUPPRESS, metavar="URL")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser(Command.PAGES, help="list registered page paths", parents=[common])
    _add_snapshot_parser(sub, common)
    sub.add_parser(
        Command.CALLBACKS,
        help="list all callbacks and what they are wired to",
        parents=[common],
    )
    _add_invoke_parser(sub, common)
    _add_set_explore_parsers(sub, common)
    sub.add_parser(Command.HEALTH, help="check the app is put together correctly", parents=[common])
    _add_session_parser(sub, common)
    _add_serve_parser(sub, common)


def _add_snapshot_parser(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    snap = sub.add_parser(
        Command.SNAPSHOT, help="show the UI of one page as JSON", parents=[common]
    )
    snap.add_argument("--path", default="/", help="page path (default: /)")
    snap.add_argument(
        "--format",
        choices=["tree", "flat"],
        default="tree",
        help="tree: nested like the page; flat: one entry per component",
    )
    snap.add_argument(
        "--frontend",
        action="store_true",
        help="keep style/class props for frontend work",
    )


def _add_invoke_parser(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    inv = sub.add_parser(
        Command.INVOKE, help="run one callback and show its output", parents=[common]
    )
    inv.add_argument("--output", required=True, help="callback output id (or part of it)")
    inv.add_argument(
        "--set",
        dest="set_specs",
        action="append",
        default=[],
        metavar="ID.PROP=VALUE",
        help="input value to use, e.g. --set data-dropdown.value=margin (repeatable)",
    )


def _add_set_explore_parsers(
    sub: argparse._SubParsersAction, common: argparse.ArgumentParser
) -> None:
    st = sub.add_parser(
        Command.SET, help="change one input and show what changed", parents=[common]
    )
    st.add_argument("spec", metavar="ID.PROP=VALUE", help="e.g. data-dropdown.value=margin")

    ex = sub.add_parser(
        Command.EXPLORE,
        help="try every option of one input and collect the outputs",
        parents=[common],
    )
    ex.add_argument("spec", metavar="ID.PROP", help="e.g. data-dropdown.value")


def _add_session_parser(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    se = sub.add_parser(
        Command.SESSION,
        help="show or reset the daemon's remembered values",
        parents=[common],
    )
    se.add_argument(
        "session_action",
        nargs="?",
        choices=["show", "reset"],
        default="show",
        help="show (default) or reset",
    )


def _add_serve_parser(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    sv = sub.add_parser(
        Command.SERVE,
        help="keep the app warm in a daemon other commands auto-attach to",
        parents=[common],
    )
    serve_actions = sv.add_mutually_exclusive_group()
    serve_actions.add_argument(
        "--status", action="store_const", const=ServeAction.STATUS, dest="serve_action"
    )
    serve_actions.add_argument(
        "--stop", action="store_const", const=ServeAction.STOP, dest="serve_action"
    )
    sv.set_defaults(serve_action=ServeAction.START)


def _dispatch(args: argparse.Namespace) -> int:
    try:
        if args.command is Command.SERVE:
            from . import daemon

            return daemon.serve(_app_spec(args), action=args.serve_action)
        result = _run_args(args)
    except Exception as error:  # noqa: BLE001 - CLI boundary, report and exit
        print(f"error: {error}", file=sys.stderr)
        return 1

    if isinstance(result, int):
        return result
    _print(result)
    return 0


def _app_spec(args: argparse.Namespace) -> str:
    """The identity a daemon is keyed by: the --app spec or ./app.py's path."""
    if getattr(args, "app", None):
        return str(args.app)
    return str(Path("app.py").resolve())


def _run_args(args: argparse.Namespace) -> JsonValue | int:
    """Auto-attach to the app's daemon; otherwise run in-process as before."""
    url = getattr(args, "url", None) or os.environ.get("DIJ_URL")
    if url:
        if getattr(args, "app", None):
            raise RuntimeError("pass either --app or --url, not both")
        return _run(load.attach(url), args)
    conn = _daemon_connection(args)
    if conn is not None:
        return _run_via_daemon(conn, args)
    if args.command is Command.SESSION:
        raise RuntimeError("session needs a running daemon; start one with `dij serve`")
    spec = _app_spec(args)
    print(
        f"dij: no daemon for {spec}; running in-process (dij serve to start one)",
        file=sys.stderr,
    )
    return _run(load.session(getattr(args, "app", None)), args)


def _daemon_connection(args: argparse.Namespace) -> DaemonConnection | None:
    from . import daemon

    return daemon.try_connect(_app_spec(args))


def _run_via_daemon(conn: DaemonConnection, args: argparse.Namespace) -> JsonValue | int:
    try:
        response = conn.call(_request_from_args(args))
    except ConnectionError:
        print("dij: daemon lost; running in-process for this call", file=sys.stderr)
        return _run(load.session(getattr(args, "app", None)), args)
    if response.error is not None:
        print(f"error: {response.error}", file=sys.stderr)
        return response.exit_code or 1
    if response.reloaded:
        print("dij: app source changed; daemon reloaded and reset the session", file=sys.stderr)
    if args.command is Command.HEALTH:
        print(cast("str", response.result))
        return response.exit_code
    return response.result


def _request_from_args(args: argparse.Namespace) -> Request:
    from . import daemon

    match args.command:
        case Command.SNAPSHOT:
            return daemon.Request(
                command=daemon.Command.SNAPSHOT,
                path=args.path,
                fmt=args.format,
                frontend=args.frontend,
            )
        case Command.INVOKE:
            return daemon.Request(
                command=daemon.Command.INVOKE,
                output=args.output,
                set_specs=tuple(args.set_specs),
            )
        case Command.SET | Command.EXPLORE:
            return daemon.Request(
                command=daemon.Command(args.command.value), spec=args.spec
            )
        case Command.SESSION:
            return daemon.Request(
                command=daemon.Command.SESSION,
                session=daemon.SessionAction(getattr(args, "session_action", "show")),
            )
        case _:
            return daemon.Request(command=daemon.Command(args.command.value))


def _run(app_session: load.AppSession, args: argparse.Namespace) -> JsonValue | int:
    match args.command:
        case Command.PAGES:
            return [page.path for page in app_session.pages()]
        case Command.SNAPSHOT:
            tree = layout_views.fill_defaults(
                app_session.page_layout(args.path), app_session.dependencies()
            )
            view = layout_views.snapshot(
                tree, app_session.dependencies(), args.format, frontend=args.frontend
            )
            if isinstance(view, layout_views.NodeView):
                return view.to_json()
            return [row.to_json() for row in view]
        case Command.CALLBACKS:
            return [summary.to_json() for summary in callback_graph.callback_map(app_session)]
        case Command.INVOKE:
            settings = invocations.parse_set_specs(args.set_specs)
            return invocations.invoke(app_session, args.output, settings).outputs
        case Command.SET:
            return invocations.apply_set(app_session, args.spec).to_json()
        case Command.EXPLORE:
            return [result.to_json() for result in invocations.explore(app_session, args.spec)]
        case Command.HEALTH:
            checks = run_checks(app_session)
            for check in checks:
                print(f"{check.status:<5} {check.message}")
            return 1 if has_failures(checks) else 0
        case Command.SESSION:
            raise RuntimeError("session needs a running daemon; start one with `dij serve`")


def _print(value: JsonValue | JsonObj) -> None:
    print(json.dumps(value, indent=2))


if __name__ == "__main__":
    sys.exit(main())
