"""Shared client-side session state and layout overlay.

Models what a browser tab holds (`id.prop` values) and overlays those values
onto Dash layout trees for both `dij serve` and in-process test flows.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Protocol, cast

from dash_interaction_json.load import AppSession
from dash_interaction_json.models import (
    Children,
    ComponentNode,
    JsonValue,
    parse_tree,
)


class PropSetting(Protocol):
    """Any typed (id, prop, value) update that can be recorded in SessionState."""

    @property
    def id(self) -> str: ...

    @property
    def prop(self) -> str: ...

    @property
    def value(self) -> JsonValue: ...


@dataclass(frozen=True, slots=True)
class SessionState:
    """What a browser tab holds: the current value of every prop changed or
    returned by a callback, keyed as `"id.prop"`."""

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

    def with_setting(self, setting: PropSetting) -> SessionState:
        return self.with_output(setting.id, setting.prop, setting.value)

    def with_settings(self, settings: Iterable[PropSetting]) -> SessionState:
        state = self
        for setting in settings:
            state = state.with_setting(setting)
        return state

    def with_output(self, id_: str, prop: str, value: JsonValue) -> SessionState:
        return SessionState(values={**self.values, f"{id_}.{prop}": value})

    def reset(self) -> SessionState:
        return SessionState()


def overlay_tree(
    tree: Children,
    state: SessionState,
    *,
    seen: frozenset[str] = frozenset(),
) -> Children:
    """Return a copy of `tree` with every remembered `"id.prop"` applied.

    Dynamically returned `children` (strings, dicts, or component lists) are
    parsed into `ComponentNode`s and overlaid recursively so newly mounted
    subtrees are visible to snapshots, props lookups, and later interactions.
    """
    if isinstance(tree, list):
        return [overlay_tree(item, state, seen=seen) for item in tree]
    if not isinstance(tree, ComponentNode):
        return tree
    if not isinstance(tree.id, str):
        return tree.model_copy(update={"children": overlay_tree(tree.children, state, seen=seen)})
    if tree.id in seen:
        return tree
    next_seen = seen | {tree.id}
    props = state.props_for(tree.id)
    if "children" in props:
        children_value = props.pop("children")
        child = overlay_tree(parse_tree(children_value), state, seen=next_seen)
    else:
        child = overlay_tree(tree.children, state, seen=next_seen)
    return tree.model_copy(update={"props": {**tree.props, **props}, "children": child})


@dataclass(frozen=True, slots=True)
class StatefulAppSession(AppSession):
    """AppSession whose layouts already carry remembered SessionState values."""

    state: SessionState = field(default_factory=SessionState)

    def raw_layout(self, path: str = "/") -> ComponentNode:
        return cast("ComponentNode", overlay_tree(AppSession.raw_layout(self, path), self.state))

    def page_layout(self, path: str = "/") -> Children:
        return overlay_tree(AppSession.page_layout(self, path), self.state)
