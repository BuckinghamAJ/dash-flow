"""The `dash-flow` (`dflow`) command: point it at a Dash app, get JSON back."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from dash_flow import __version__, commands, daemon, load
from dash_flow.config import Config
from dash_flow.daemon.protocol import (
    Command,
    DaemonConnection,
    Request,
    SessionAction,
)
from dash_flow.daemon.serve import ServeAction
from dash_flow.errors import DaemonError, ParseError
from dash_flow.models import JsonObj, JsonValue


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    return _dispatch(args)


def _parse(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="dash-flow",
        description="Inspect a Dash app headlessly: pages, UI, callbacks, health.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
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
        help="attach to a running Dash server, e.g. http://localhost:8050 (or set DASH_FLOW_URL)",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        default=False,
        help="suppress informational notices on stderr",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        default=False,
        help="output compact single-line JSON",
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
    common.add_argument("-q", "--quiet", action="store_true", default=argparse.SUPPRESS)
    common.add_argument("--compact", action="store_true", default=argparse.SUPPRESS)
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
    health_parser = sub.add_parser(
        Command.HEALTH, help="check the app is put together correctly", parents=[common]
    )
    health_parser.add_argument(
        "--strict",
        action="store_true",
        help="treat warnings as failures (exit 1)",
    )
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
        config = Config.load()
        if args.command is Command.SERVE:
            return _run_serve(args, config)
        outcome = _run_args(args, config)
    except Exception as error:  # noqa: BLE001 - CLI boundary, report and exit
        print(f"error: {error}", file=sys.stderr)
        return 1

    if isinstance(outcome, int):
        return outcome
    compact = bool(args.compact or config.compact)
    _print(outcome.payload, compact=compact)
    return outcome.exit_code


def _run_serve(args: argparse.Namespace, config: Config) -> int:
    if getattr(args, "url", None):
        raise ParseError("--url cannot be used with serve")
    spec = _app_spec(getattr(args, "app", None), config)
    result = daemon.serve(spec, action=args.serve_action)
    if result.stdout is not None:
        print(result.stdout)
    if result.stderr is not None:
        print(result.stderr, file=sys.stderr)
    return result.exit_code


def _app_spec(cli_app: str | None, config: Config) -> str:
    """The identity a daemon is keyed by: CLI --app, config.app, or ./app.py's path."""
    target = cli_app or config.app
    if target:
        return str(target)
    return str(Path("app.py").resolve())


def _resolve_target(args: argparse.Namespace, config: Config) -> tuple[str | None, str | None]:
    """Return (app_arg, url) with precedence: CLI flags > env > pyproject.toml."""
    cli_app: str | None = getattr(args, "app", None)
    cli_url: str | None = getattr(args, "url", None)
    if cli_app and cli_url:
        raise ParseError("pass either --app or --url, not both")
    if cli_url:
        return None, cli_url
    if cli_app:
        return cli_app, None
    if config.url:
        return None, config.url
    return config.app, None


def _notice(message: str, *, quiet: bool) -> None:
    if not quiet:
        print(message, file=sys.stderr)


def _run_args(args: argparse.Namespace, config: Config) -> commands.CommandOutcome | int:
    """Auto-attach to the app's daemon; otherwise run in-process as before."""
    quiet = bool(args.quiet or config.quiet)
    request = _request_from_args(args, config)
    app_arg, url = _resolve_target(args, config)
    if url:
        return commands.execute(load.attach(url), request)
    spec = _app_spec(app_arg, config)
    conn = daemon.try_connect(spec)
    if conn is not None:
        return _run_via_daemon(conn, request, app_arg, quiet=quiet)
    if args.command is Command.SESSION:
        raise DaemonError("session needs a running daemon; start one with `dash-flow serve`")
    _notice(
        f"dash-flow: no daemon for {spec}; running in-process (dash-flow serve to start one)",
        quiet=quiet,
    )
    return commands.execute(load.session(app_arg), request)


def _run_via_daemon(
    conn: DaemonConnection,
    request: Request,
    app_arg: str | None,
    *,
    quiet: bool = False,
) -> commands.CommandOutcome | int:
    try:
        response = conn.call(request)
    except ConnectionError:
        _notice("dash-flow: daemon lost; running in-process for this call", quiet=quiet)
        return commands.execute(load.session(app_arg), request)
    if response.error is not None:
        print(f"error: {response.error}", file=sys.stderr)
        return response.exit_code or 1
    if response.reloaded:
        _notice(
            "dash-flow: app source changed; daemon reloaded and reset the session",
            quiet=quiet,
        )
    return commands.CommandOutcome(payload=response.result, exit_code=response.exit_code)


def _request_from_args(args: argparse.Namespace, config: Config) -> Request:
    match args.command:
        case Command.SNAPSHOT:
            return Request(
                command=Command.SNAPSHOT,
                path=args.path,
                fmt=args.format,
                frontend=args.frontend,
            )
        case Command.INVOKE:
            return Request(
                command=Command.INVOKE,
                output=args.output,
                set_specs=tuple(args.set_specs),
            )
        case Command.SET | Command.EXPLORE:
            return Request(command=args.command, spec=args.spec)
        case Command.HEALTH:
            return Request(
                command=Command.HEALTH,
                strict=bool(args.strict or config.health_strict),
            )
        case Command.SESSION:
            return Request(
                command=Command.SESSION,
                session=SessionAction(getattr(args, "session_action", "show")),
            )
        case _:
            return Request(command=args.command)


def _print(value: JsonValue | JsonObj, *, compact: bool = False) -> None:
    if compact:
        print(json.dumps(value, separators=(",", ":")))
    else:
        print(json.dumps(value, indent=2))


if __name__ == "__main__":
    sys.exit(main())
