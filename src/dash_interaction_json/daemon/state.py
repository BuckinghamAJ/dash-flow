"""The session: the client-side value model a browser tab would hold."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from http.server import ThreadingHTTPServer
from typing import cast

import dash

from dash_interaction_json.daemon.protocol import DaemonInfo
from dash_interaction_json.invoke import InputSetting
from dash_interaction_json.load import AppSession, Transport
from dash_interaction_json.models import Children, ComponentNode, JsonValue


@dataclass(frozen=True, slots=True)
class SessionState:
    """What a browser tab would be holding: the current value of every prop
    the agent has changed or caused to change, keyed "id.prop"."""

    values: Mapping[str, JsonValue] = field(default_factory=dict)

    def get(self, id_: str, prop: str) -> JsonValue | None:
        return self.values.get(f"{id_}.{prop}")

    def props_for(self, id_: str) -> dict[str, JsonValue]:
        prefix = f"{id_}."
        return {
            key.removeprefix(prefix): value
            for key, value in self.values.items()
            if key.startswith(prefix)
        }

    def with_setting(self, setting: InputSetting) -> SessionState:
        return self.with_output(setting.id, setting.prop, setting.value)

    def with_settings(self, settings: Iterable[InputSetting]) -> SessionState:
        state = self
        for setting in settings:
            state = state.with_setting(setting)
        return state

    def with_output(self, id_: str, prop: str, value: JsonValue) -> SessionState:
        return SessionState(values={**self.values, f"{id_}.{prop}": value})

    def reset(self) -> SessionState:
        return SessionState()


def overlay_tree(tree: Children, state: SessionState) -> Children:
    """The one place session values enter the existing library: a copy of the
    layout with every remembered "id.prop" applied. A remembered `children`
    value that is a string becomes the node's text."""
    if isinstance(tree, list):
        return [overlay_tree(item, state) for item in tree]
    if not isinstance(tree, ComponentNode):
        return tree
    child = overlay_tree(tree.children, state)
    if not isinstance(tree.id, str):
        return tree.model_copy(update={"children": child})
    props = state.props_for(tree.id)
    children_value = props.pop("children", None)
    if isinstance(children_value, str):
        child = children_value
    return tree.model_copy(update={"props": {**tree.props, **props}, "children": child})


@dataclass(frozen=True, slots=True)
class _SessionAppSession(AppSession):
    """AppSession whose layouts carry the session values, so commands.execute and
    everything it calls (component_props, fill_defaults, snapshot) see the
    session with no overlay parameters."""

    state: SessionState = field(default_factory=SessionState)

    def raw_layout(self, path: str = "/") -> ComponentNode:
        return cast("ComponentNode", overlay_tree(AppSession.raw_layout(self, path), self.state))

    def page_layout(self, path: str = "/") -> Children:
        return overlay_tree(AppSession.page_layout(self, path), self.state)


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
        return _SessionAppSession(client=self.client, app=self.app, state=self.session_state)

    def info(self) -> DaemonInfo:
        port = self.server.server_address[1] if self.server else 0
        return DaemonInfo(
            app_spec=self.app_spec,
            pid=os.getpid(),
            port=port,
            started_at=self.started_at,
            fingerprint=self.fingerprint,
        )
