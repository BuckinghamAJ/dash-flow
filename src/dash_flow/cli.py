"""The `dash-flow` (`dflow`) command: point it at a Dash app, get JSON back."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from dash_flow import __version__, client, commands, daemon
from dash_flow.commands import Command, Request, SessionAction
from dash_flow.config import Config
from dash_flow.daemon import DaemonRequest, HttpDaemonConnection, ServeAction
from dash_flow.errors import DaemonError, ParseError
from dash_flow.parse import JsonObj, JsonValue

_SERVE_COMMAND = "serve"


@dataclass(frozen=True, slots=True)
class _CliInvocation:
    """Resolved CLI options merged with `Config`."""

    app_target: str
    url: str | None
    quiet: bool
    compact: bool
    max_cascade_steps: int
    request: Request | None
    serve_action: ServeAction = ServeAction.START


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for `dash-flow` / `dflow`."""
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
    return parser.parse_args(argv)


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
        dest="prop_assignments",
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
    st.add_argument("prop_arg", metavar="ID.PROP=VALUE", help="e.g. data-dropdown.value=margin")

    ex = sub.add_parser(
        Command.EXPLORE,
        help="try every option of one input and collect the outputs",
        parents=[common],
    )
    ex.add_argument("prop_arg", metavar="ID.PROP", help="e.g. data-dropdown.value")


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
        _SERVE_COMMAND,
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


def _resolve_target(
    raw_command: str, args: argparse.Namespace, config: Config
) -> tuple[str, str | None]:
    default_app = str(Path("app.py").resolve())
    cli_app: str | None = getattr(args, "app", None)
    cli_url: str | None = getattr(args, "url", None)
    if raw_command == _SERVE_COMMAND:
        if cli_url:
            raise ParseError("--url cannot be used with serve")
        return cli_app or config.app or default_app, None
    if cli_app and cli_url:
        raise ParseError("pass either --app or --url, not both")
    if cli_url:
        return config.app or default_app, cli_url
    if cli_app:
        return cli_app, None
    if config.url:
        return config.app or default_app, config.url
    return config.app or default_app, None


def _request_from_args(command: Command, args: argparse.Namespace) -> Request:
    match command:
        case Command.SNAPSHOT:
            return Request(command=Command.SNAPSHOT, path=args.path, frontend=args.frontend)
        case Command.INVOKE:
            return Request(
                command=Command.INVOKE,
                output=args.output,
                prop_assignments=tuple(args.prop_assignments),
            )
        case Command.SET | Command.EXPLORE:
            return Request(command=command, prop_arg=args.prop_arg)
        case Command.HEALTH:
            return Request(command=Command.HEALTH, strict=bool(args.strict))
        case Command.SESSION:
            return Request(
                command=Command.SESSION,
                session=SessionAction(getattr(args, "session_action", "show")),
            )
        case _:
            return Request(command=command)


def _build_invocation(args: argparse.Namespace, config: Config) -> _CliInvocation:
    raw_command = str(args.command)
    app_target, url = _resolve_target(raw_command, args, config)
    quiet = bool(getattr(args, "quiet", False))
    compact = bool(getattr(args, "compact", False))
    if raw_command == _SERVE_COMMAND:
        return _CliInvocation(
            app_target=app_target,
            url=None,
            quiet=quiet,
            compact=compact,
            max_cascade_steps=config.max_cascade_steps,
            request=None,
            serve_action=getattr(args, "serve_action", ServeAction.START),
        )
    return _CliInvocation(
        app_target=app_target,
        url=url,
        quiet=quiet,
        compact=compact,
        max_cascade_steps=config.max_cascade_steps,
        request=_request_from_args(Command(raw_command), args),
    )


def _dispatch(args: argparse.Namespace) -> int:
    try:
        invocation = _build_invocation(args, Config.load())
        if invocation.request is None:
            return _run_serve(invocation)
        outcome = _run_invocation(invocation, invocation.request)
    except Exception as error:  # noqa: BLE001 - CLI boundary, report and exit
        print(f"error: {error}", file=sys.stderr)
        return 1

    if isinstance(outcome, int):
        return outcome
    _print(outcome.payload, compact=invocation.compact)
    return outcome.exit_code


def _run_serve(invocation: _CliInvocation) -> int:
    result = daemon.serve(invocation.app_target, action=invocation.serve_action)
    if result.stdout is not None:
        print(result.stdout)
    if result.stderr is not None:
        print(result.stderr, file=sys.stderr)
    return result.exit_code


def _notice(message: str, *, quiet: bool) -> None:
    if not quiet:
        print(message, file=sys.stderr)


def _run_invocation(invocation: _CliInvocation, request: Request) -> commands.CommandOutcome | int:
    """Auto-attach to the app's daemon; otherwise run in-process."""
    if invocation.url:
        return commands.execute(
            client.connect_url(invocation.url, max_cascade_steps=invocation.max_cascade_steps),
            request,
        )
    conn = daemon.try_connect(invocation.app_target)
    if conn is not None:
        return _run_via_daemon(conn, request, quiet=invocation.quiet)
    if request.command is Command.SESSION:
        raise DaemonError("session needs a running daemon; start one with `dash-flow serve`")
    _notice(
        f"dash-flow: no daemon for {invocation.app_target}; running in-process "
        "(dash-flow serve to start one)",
        quiet=invocation.quiet,
    )
    return commands.execute(
        client.open_client(invocation.app_target, max_cascade_steps=invocation.max_cascade_steps),
        request,
    )


def _run_via_daemon(
    conn: HttpDaemonConnection,
    request: Request,
    *,
    quiet: bool = False,
) -> commands.CommandOutcome | int:
    try:
        response = conn.call(DaemonRequest.from_request(request))
    except ConnectionError as error:
        raise DaemonError(
            "lost connection to dash-flow daemon; restart with `dash-flow serve`"
        ) from error
    if response.error is not None:
        print(f"error: {response.error}", file=sys.stderr)
        return response.exit_code or 1
    if response.reloaded:
        _notice(
            "dash-flow: app source changed; daemon reloaded and reset the session",
            quiet=quiet,
        )
    return commands.CommandOutcome(payload=response.result, exit_code=response.exit_code)


def _print(value: JsonValue | JsonObj, *, compact: bool = False) -> None:
    if compact:
        print(json.dumps(value, separators=(",", ":")))
    else:
        print(json.dumps(value, indent=2))


if __name__ == "__main__":
    sys.exit(main())
