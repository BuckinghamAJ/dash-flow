"""The `dij` command: point it at a Dash app, get JSON back."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import callbacks as cb_mod
from . import invoke as inv_mod
from . import layout as L
from . import load
from .health import has_failures, run_checks


def main(argv: list[str] | None = None) -> int:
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
    # Same flag accepted after the subcommand; SUPPRESS keeps the main
    # parser's value when the subcommand form is not used.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--app", default=argparse.SUPPRESS, metavar="MODULE:VAR")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("pages", help="list registered page paths", parents=[common])

    snap = sub.add_parser("snapshot", help="show the UI of one page as JSON", parents=[common])
    snap.add_argument("--path", default="/", help="page path (default: /)")
    snap.add_argument(
        "--format",
        choices=["tree", "flat"],
        default="tree",
        help="tree: nested like the page; flat: one entry per component",
    )

    sub.add_parser(
        "callbacks", help="list all callbacks and what they are wired to", parents=[common]
    )

    inv = sub.add_parser("invoke", help="run one callback and show its output", parents=[common])
    inv.add_argument("--output", required=True, help="callback output id (or part of it)")
    inv.add_argument(
        "--set",
        dest="set_specs",
        action="append",
        default=[],
        metavar="ID.PROP=VALUE",
        help="input value to use, e.g. --set data-dropdown.value=margin (repeatable)",
    )

    st = sub.add_parser("set", help="change one input and show what changed", parents=[common])
    st.add_argument("spec", metavar="ID.PROP=VALUE", help="e.g. data-dropdown.value=margin")

    ex = sub.add_parser(
        "explore",
        help="try every option of one input and collect the outputs",
        parents=[common],
    )
    ex.add_argument("spec", metavar="ID.PROP", help="e.g. data-dropdown.value")

    sub.add_parser("health", help="check the app is put together correctly", parents=[common])

    args = parser.parse_args(argv)

    try:
        app_session = load.session(args.app)
    except Exception as e:  # noqa: BLE001 - CLI boundary, report and exit
        print(f"error: {e}", file=sys.stderr)
        return 1

    try:
        if args.command == "pages":
            _print([p["path"] for p in app_session.pages()])
            return 0
        if args.command == "snapshot":
            page = app_session.page_layout(args.path)
            page = L.fill_defaults(page, app_session)
            _print(L.snapshot(page, app_session.dependencies(), args.format))
            return 0
        if args.command == "callbacks":
            _print(cb_mod.callback_map(app_session))
            return 0
        if args.command == "invoke":
            _print(
                inv_mod.invoke(
                    app_session,
                    args.output,
                    inv_mod.parse_set_specs(args.set_specs),
                )
            )
            return 0
        if args.command == "set":
            _print(inv_mod.apply_set(app_session, args.spec))
            return 0
        if args.command == "explore":
            _print(inv_mod.explore(app_session, args.spec))
            return 0
        if args.command == "health":
            checks = run_checks(app_session)
            for check in checks:
                print(f"{check.status:<5} {check.message}")
            return 1 if has_failures(checks) else 0
    except Exception as e:  # noqa: BLE001 - CLI boundary, report and exit
        print(f"error: {e}", file=sys.stderr)
        return 1

    return 0


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2))


if __name__ == "__main__":
    sys.exit(main())
