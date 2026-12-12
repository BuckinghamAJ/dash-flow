"""Browser-tab session state, tree prop overlays, and default `n_clicks` filling."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import chain

from dash_flow.layout.model import Children, ComponentNode, parse_tree
from dash_flow.parse import (
    JsonValue,
    PropChange,
    WildcardId,
    can_trigger_pattern,
    canonical_id,
    has_wildcard,
)
from dash_flow.types import Callback


@dataclass(frozen=True, slots=True)
class SessionState:
    """Remembered prop overrides keyed by `{component_id: {prop: value}}`."""

    props_by_id: Mapping[str, Mapping[str, JsonValue]] = field(default_factory=dict)

    def props_for(self, component_id: str) -> dict[str, JsonValue]:
        """Return remembered props for one component ID."""
        bucket = self.props_by_id.get(canonical_id(component_id))
        return dict(bucket) if bucket is not None else {}

    def with_change(self, change: PropChange) -> SessionState:
        """Return a new `SessionState` with one `PropChange` recorded."""
        return self.with_output(change.id, change.prop, change.value)

    def with_changes(self, changes: Iterable[PropChange]) -> SessionState:
        """Return a new `SessionState` with multiple `PropChange` items recorded."""
        return self.with_updates((change.id, change.prop, change.value) for change in changes)

    def with_output(self, component_id: str, prop: str, value: JsonValue) -> SessionState:
        """Return a new `SessionState` with one `(component_id, prop, value)` recorded."""
        cid = canonical_id(component_id)
        merged: dict[str, dict[str, JsonValue]] = {k: dict(v) for k, v in self.props_by_id.items()}
        merged.setdefault(cid, {})[prop] = value
        return SessionState(props_by_id=merged)

    def with_updates(self, updates: Iterable[tuple[str, str, JsonValue]]) -> SessionState:
        """Return a new `SessionState` with multiple `(id, prop, value)` updates applied."""
        merged: dict[str, dict[str, JsonValue]] = {k: dict(v) for k, v in self.props_by_id.items()}
        for component_id, prop, value in updates:
            cid = canonical_id(component_id)
            merged.setdefault(cid, {})[prop] = value
        return SessionState(props_by_id=merged)

    def to_flat_dict(self) -> dict[str, JsonValue]:
        """Serialize remembered overrides as `{"id.prop": value}` for `dash-flow session`."""
        return {
            f"{cid}.{prop}": value
            for cid, props in self.props_by_id.items()
            for prop, value in props.items()
        }


def overlay_tree(
    tree: Children,
    state: SessionState,
    *,
    seen: frozenset[str] = frozenset(),
) -> Children:
    """Return a copy of `tree` with every remembered prop override applied."""
    if not state.props_by_id:
        return tree
    return _overlay_children(tree, state.props_by_id, seen)


def _overlay_children(
    tree: Children,
    props_by_id: Mapping[str, Mapping[str, JsonValue]],
    seen: frozenset[str],
) -> Children:
    if isinstance(tree, list):
        return [_overlay_children(item, props_by_id, seen) for item in tree]
    if isinstance(tree, ComponentNode):
        return _overlay_node(tree, props_by_id, seen)
    return tree


def _overlay_node(
    node: ComponentNode,
    props_by_id: Mapping[str, Mapping[str, JsonValue]],
    seen: frozenset[str],
) -> ComponentNode:
    if node.id is None:
        return ComponentNode(
            type=node.type,
            namespace=node.namespace,
            id=None,
            props=node.props,
            children=_overlay_children(node.children, props_by_id, seen),
        )
    cid = canonical_id(node.id)
    if cid in seen:
        return node
    next_seen = seen | {cid}
    overrides = props_by_id.get(cid)
    if overrides is None:
        return ComponentNode(
            type=node.type,
            namespace=node.namespace,
            id=node.id,
            props=node.props,
            children=_overlay_children(node.children, props_by_id, next_seen),
        )
    if "children" in overrides:
        child = _overlay_children(parse_tree(overrides["children"]), props_by_id, next_seen)
        new_props = {**node.props, **{k: v for k, v in overrides.items() if k != "children"}}
    else:
        child = _overlay_children(node.children, props_by_id, next_seen)
        new_props = {**node.props, **overrides}
    return ComponentNode(
        type=node.type,
        namespace=node.namespace,
        id=node.id,
        props=new_props,
        children=child,
    )


def fill_n_clicks(tree: Children, callbacks: Sequence[Callback]) -> Children:
    """Ensure every `n_clicks` prop read by any callback starts at `0` in `tree`."""
    concrete_ids: set[str] = set()
    wildcard_ids: list[str | WildcardId] = []
    for callback in callbacks:
        for ref in chain(callback.inputs, callback.state):
            if ref.prop != "n_clicks":
                continue
            if has_wildcard(ref.id):
                wildcard_ids.append(ref.id)
            else:
                concrete_ids.add(canonical_id(ref.id))
    if not concrete_ids and not wildcard_ids:
        return tree
    return _fill_n_clicks_tree(tree, frozenset(concrete_ids), tuple(wildcard_ids))


def _wants_n_clicks(
    cid: str,
    concrete_ids: frozenset[str],
    wildcard_ids: tuple[str | WildcardId, ...],
) -> bool:
    if cid in concrete_ids:
        return True
    return any(can_trigger_pattern(tpl, cid) for tpl in wildcard_ids)


def _fill_n_clicks_tree(
    tree: Children,
    concrete_ids: frozenset[str],
    wildcard_ids: tuple[str | WildcardId, ...],
) -> Children:
    if isinstance(tree, list):
        return [_fill_n_clicks_tree(child, concrete_ids, wildcard_ids) for child in tree]
    if not isinstance(tree, ComponentNode):
        return tree
    props = tree.props
    if (
        tree.id is not None
        and "n_clicks" not in props
        and _wants_n_clicks(canonical_id(tree.id), concrete_ids, wildcard_ids)
    ):
        props = {**props, "n_clicks": 0}
    return ComponentNode(
        type=tree.type,
        namespace=tree.namespace,
        id=tree.id,
        props=props,
        children=_fill_n_clicks_tree(tree.children, concrete_ids, wildcard_ids),
    )
