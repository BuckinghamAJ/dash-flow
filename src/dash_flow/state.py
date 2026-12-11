"""Shared client-side session state and layout overlay.

Models what a browser tab holds (`id.prop` values) and overlays those values
onto Dash layout trees for both `dash-flow serve` and in-process test flows.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import cast

from dash_flow.invoke import InputSetting
from dash_flow.load import AppSession
from dash_flow.models import (
    CallbackSpec,
    Children,
    ComponentNode,
    JsonValue,
    parse_tree,
)
from dash_flow.pattern import canonical_id


@dataclass(frozen=True, slots=True)
class SessionState:
    """What a browser tab holds: the current value of every prop changed or
    returned by a callback, keyed as `"id.prop"`."""

    values: Mapping[str, JsonValue] = field(default_factory=dict)
    _by_id_cache: dict[str, dict[str, JsonValue]] | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def props_by_id(self) -> Mapping[str, Mapping[str, JsonValue]]:
        """Lazily index `"id.prop"` entries by component id for O(1) lookup."""
        if self._by_id_cache is None:
            grouped: dict[str, dict[str, JsonValue]] = {}
            for key, value in self.values.items():
                id_, sep, prop = key.rpartition(".")
                if not sep:
                    continue
                bucket = grouped.get(id_)
                if bucket is None:
                    grouped[id_] = {prop: value}
                else:
                    bucket[prop] = value
            # Internal cache on frozen SessionState; `values` is immutable per instance.
            object.__setattr__(self, "_by_id_cache", grouped)
        return cast("dict[str, dict[str, JsonValue]]", self._by_id_cache)

    def props_for(self, id_: str) -> dict[str, JsonValue]:
        bucket = self.props_by_id().get(canonical_id(id_))
        return dict(bucket) if bucket is not None else {}

    def with_setting(self, setting: InputSetting) -> SessionState:
        return self.with_output(setting.id, setting.prop, setting.value)

    def with_settings(self, settings: Iterable[InputSetting]) -> SessionState:
        merged = dict(self.values)
        for setting in settings:
            merged[f"{canonical_id(setting.id)}.{setting.prop}"] = setting.value
        return SessionState(values=merged)

    def with_output(self, id_: str, prop: str, value: JsonValue) -> SessionState:
        return SessionState(values={**self.values, f"{canonical_id(id_)}.{prop}": value})

    def with_updates(self, updates: Iterable[tuple[str, str, JsonValue]]) -> SessionState:
        """Return a new SessionState with multiple `(id, prop, value)` updates applied."""
        merged = dict(self.values)
        for id_, prop, value in updates:
            merged[f"{canonical_id(id_)}.{prop}"] = value
        return SessionState(values=merged)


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
    if not state.values:
        return tree
    return _overlay_indexed(tree, state.props_by_id(), seen)


def _overlay_indexed(
    tree: Children,
    by_id: Mapping[str, Mapping[str, JsonValue]],
    seen: frozenset[str],
) -> Children:
    if isinstance(tree, list):
        updated = [_overlay_indexed(item, by_id, seen) for item in tree]
        if all(new is old for new, old in zip(updated, tree, strict=True)):
            return tree
        return updated
    if not isinstance(tree, ComponentNode):
        return tree
    return _overlay_node(tree, by_id, seen)


def _overlay_node(
    node: ComponentNode,
    by_id: Mapping[str, Mapping[str, JsonValue]],
    seen: frozenset[str],
) -> ComponentNode:
    if node.id is None:
        child = _overlay_indexed(node.children, by_id, seen)
        if child is node.children:
            return node
        return ComponentNode.model_construct(
            type=node.type,
            namespace=node.namespace,
            id=node.id,
            props=node.props,
            children=child,
        )
    cid = canonical_id(node.id)
    if cid in seen:
        return node
    next_seen = seen | {cid}
    overrides = by_id.get(cid)
    if overrides is None:
        child = _overlay_indexed(node.children, by_id, next_seen)
        if child is node.children:
            return node
        return ComponentNode.model_construct(
            type=node.type,
            namespace=node.namespace,
            id=node.id,
            props=node.props,
            children=child,
        )
    if "children" in overrides:
        child = _overlay_indexed(parse_tree(overrides["children"]), by_id, next_seen)
        new_props = (
            node.props
            if len(overrides) == 1
            else {**node.props, **{k: v for k, v in overrides.items() if k != "children"}}
        )
    else:
        child = _overlay_indexed(node.children, by_id, next_seen)
        new_props = {**node.props, **overrides}
    return ComponentNode.model_construct(
        type=node.type,
        namespace=node.namespace,
        id=node.id,
        props=new_props,
        children=child,
    )


@dataclass(frozen=True, slots=True)
class StatefulAppSession(AppSession):
    """AppSession whose layouts already carry remembered SessionState values."""

    state: SessionState = field(default_factory=SessionState)
    base: AppSession | None = None

    def dependencies_tuple(self) -> tuple[CallbackSpec, ...]:
        if self.base is not None:
            return self.base.dependencies_tuple()
        return AppSession.dependencies_tuple(self)

    def find_callback(self, output: str | None = None) -> CallbackSpec:
        if self.base is not None:
            return self.base.find_callback(output)
        return AppSession.find_callback(self, output)

    def is_multi_page(self) -> bool:
        if self.base is not None:
            return self.base.is_multi_page()
        return AppSession.is_multi_page(self)

    def raw_layout(self, path: str = "/") -> ComponentNode:
        return cast("ComponentNode", overlay_tree(AppSession.raw_layout(self, path), self.state))

    def page_layout(self, path: str = "/") -> Children:
        return overlay_tree(AppSession.page_layout(self, path), self.state)
