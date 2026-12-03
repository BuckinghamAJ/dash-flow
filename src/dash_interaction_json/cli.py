"""The `dij` command: point it at a Dash app, get JSON back."""

from __future__ import annotations

import argparse
import json
import os
import sys
from enum import StrEnum
from typing import Protocol

from . import callbacks as callback_graph
from . import invoke as invocations
from . import layout as layout_views
from . import load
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
    # Same flags accepted after the subcommand; SUPPRESS keeps the main
    # parser's values when the subcommand form is not used.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--app", default=argparse.SUPPRESS, metavar="MODULE:VAR")
    common.add_argument("--url", default=argparse.SUPPRESS, metavar="URL")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser(Command.PAGES, help="list registered page paths", parents=[common])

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

    sub.add_parser(
        Command.CALLBACKS,
        help="list all callbacks and what they are wired to",
        parents=[common],
    )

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

    sub.add_parser(Command.HEALTH, help="check the app is put together correctly", parents=[common])

    args = parser.parse_args(argv)
    args.command = Command(args.command)
    return args


def _dispatch(args: argparse.Namespace) -> int:
    try:
        app_session = _open_session(args)
        result = _run(app_session, args)
    except Exception as error:  # noqa: BLE001 - CLI boundary, report and exit
        print(f"error: {error}", file=sys.stderr)
        return 1

    if isinstance(result, int):
        return result
    _print(result)
    return 0


def _open_session(args: argparse.Namespace) -> load.AppSession:
    """Load in-process from --app, or attach to a running server via --url."""
    url = getattr(args, "url", None) or os.environ.get("DIJ_URL")
    if url:
        if getattr(args, "app", None):
            raise RuntimeError("pass either --app or --url, not both")
        return load.attach(url)
    return load.session(getattr(args, "app", None))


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


def _print(value: JsonValue | JsonObj) -> None:
    print(json.dumps(value, indent=2))


if __name__ == "__main__":
    sys.exit(main())
