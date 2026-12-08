"""Daemon runtime state: wraps shared SessionState for `dij serve`."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from datetime import datetime
from http.server import ThreadingHTTPServer

import dash

from dash_interaction_json.daemon.protocol import DaemonInfo
from dash_interaction_json.load import AppSession, Transport
from dash_interaction_json.state import SessionState, StatefulAppSession, overlay_tree

__all__ = ["DaemonState", "SessionState", "StatefulAppSession", "overlay_tree"]


@dataclass(slots=True)
class DaemonState:
    """Deliberately mutable: the one place in dij that owns state over time."""

    lock: threading.Lock
    app_spec: str
    app: dash.Dash
    client: Transport
    session_state: SessionState
    started_at: datetime
    fingerprint: str
    server: ThreadingHTTPServer | None = None
    stopping: bool = False

    def app_session(self) -> AppSession:
        return StatefulAppSession(client=self.client, app=self.app, state=self.session_state)

    def info(self) -> DaemonInfo:
        port = self.server.server_address[1] if self.server else 0
        return DaemonInfo(
            app_spec=self.app_spec,
            pid=os.getpid(),
            port=port,
            started_at=self.started_at,
            fingerprint=self.fingerprint,
        )
