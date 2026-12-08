"""A persistent daemon: one warm app, one session, found via a state file.

`dij serve` loads the app once and answers commands over localhost HTTP, so
repeated `dij` calls skip the import cost and share a session — the client-side
value model a browser tab would hold. The daemon reloads the app and resets the
session whenever the app's source files change.

The daemon never serves the app to a browser; it is only a control server for
`dij` commands, which auto-attach when a daemon is up and run in-process when
it is not.
"""

from dash_interaction_json.daemon.client import try_connect
from dash_interaction_json.daemon.discovery import (
    log_path,
    source_fingerprint,
    state_path,
    write_state,
)
from dash_interaction_json.daemon.protocol import (
    Command,
    DaemonConnection,
    DaemonInfo,
    Request,
    Response,
    SessionAction,
)
from dash_interaction_json.daemon.serve import ServeAction, ServeResult, serve

__all__ = [
    "Command",
    "DaemonConnection",
    "DaemonInfo",
    "Request",
    "Response",
    "ServeAction",
    "ServeResult",
    "SessionAction",
    "log_path",
    "serve",
    "source_fingerprint",
    "state_path",
    "try_connect",
    "write_state",
]
