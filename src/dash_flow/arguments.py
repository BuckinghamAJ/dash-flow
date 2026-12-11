"""Merged CLI and Config arguments boundary."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from dash_flow.config import Config
from dash_flow.daemon.protocol import Command, Request, SessionAction
from dash_flow.daemon.serve import ServeAction
from dash_flow.errors import ParseError


@dataclass(frozen=True, slots=True)
class Arguments:
    """Validated CLI flags merged with environment and pyproject.toml config."""

    command: Command
    app: str
    url: str | None
    quiet: bool
    compact: bool
    request: Request
    serve_action: ServeAction = ServeAction.START

    @staticmethod
    def from_cli(args: argparse.Namespace, config: Config) -> Arguments:
        """Merge parsed CLI arguments with loaded `Config` using CLI > env > file precedence."""
        command = Command(args.command)
        app, url = _resolve_target(command, args, config)
        serve_action = getattr(args, "serve_action", ServeAction.START)
        return Arguments(
            command=command,
            app=app,
            url=url,
            quiet=bool(getattr(args, "quiet", False) or config.quiet),
            compact=bool(getattr(args, "compact", False) or config.compact),
            request=_request_from_args(command, args, config),
            serve_action=serve_action,
        )


def _resolve_target(
    command: Command, args: argparse.Namespace, config: Config
) -> tuple[str, str | None]:
    default_app = str(Path("app.py").resolve())
    cli_app: str | None = getattr(args, "app", None)
    cli_url: str | None = getattr(args, "url", None)
    if command is Command.SERVE:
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


def _request_from_args(command: Command, args: argparse.Namespace, config: Config) -> Request:
    match command:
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
            return Request(command=command, spec=args.spec)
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
            return Request(command=command)
