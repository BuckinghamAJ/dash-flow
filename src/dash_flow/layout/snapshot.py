"""Tree-only layout snapshot annotated with callback triggers and output sources."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import chain
from typing import cast

from dash_flow.layout.model import (
    Children,
    ComponentNode,
    extract_option_values,
    iter_identified_nodes,
)
from dash_flow.parse import (
    ComponentIdLike,
    JsonObj,
    JsonValue,
    WildcardId,
    can_trigger_pattern,
    canonical_id,
    has_wildcard,
)
from dash_flow.types import Callback

type ViewTree = NodeView | str | int | float | bool | list[ViewTree] | JsonObj | None

# Props that never help an agent understand the app.
SKIP_PROPS = frozenset(
    {
        "n_clicks_timestamp",
        "disable_n_clicks",
        "key",
        "loading_state",
        "persistence",
        "persistence_type",
        "persisted_props",
    }
)
# Style props are hidden unless someone asks for frontend work.
STYLE_PROPS = frozenset({"style", "className", "class_name"})
_SKIP_NON_FRONTEND_PROPS = SKIP_PROPS | STYLE_PROPS
_SCALAR_TYPES = (str, int, float, bool)


@dataclass(frozen=True, slots=True)
class TriggerProp:
    """One prop of a component that starts a callback, and what it updates."""

    on: str
    updates: tuple[str, ...] = ()

    def to_json(self) -> JsonObj:
        return {"on": self.on, "updates": list(self.updates)}


@dataclass(frozen=True, slots=True)
class UpdatedByProp:
    """One prop of a component that a callback writes, and what causes it."""

    prop: str
    from_props: tuple[str, ...] = ()

    def to_json(self) -> JsonObj:
        return {"prop": self.prop, "from": list(self.from_props)}


@dataclass(frozen=True, slots=True)
class ComponentWiring:
    """How the callback graph wires one component id."""

    triggers: tuple[TriggerProp, ...] = ()
    updated_by: tuple[UpdatedByProp, ...] = ()
    is_input: bool = False
    is_state: bool = False
    is_output: bool = False


@dataclass(frozen=True, slots=True)
class NodeView:
    """One simplified component in a tree snapshot."""

    type: str
    id: str | WildcardId | None = None
    text: str | None = None
    props: JsonObj = field(default_factory=dict)
    triggers: tuple[TriggerProp, ...] = ()
    updated_by: tuple[UpdatedByProp, ...] = ()
    children: ViewTree = None

    def to_json(self) -> JsonObj:
        out: JsonObj = {"type": self.type}
        if self.id is not None:
            out["id"] = self.id
        if self.text is not None:
            out["text"] = self.text
        out.update(self.props)
        if self.triggers:
            out["triggers"] = [edge.to_json() for edge in self.triggers]
        if self.updated_by:
            out["updated_by"] = [edge.to_json() for edge in self.updated_by]
        if self.children and not isinstance(self.children, str):
            out["children"] = _to_json_tree(self.children)
        return out


def _to_json_tree(tree: ViewTree) -> JsonValue:
    if isinstance(tree, NodeView):
        return tree.to_json()
    if isinstance(tree, list):
        return [_to_json_tree(child) for child in tree]
    return tree


@dataclass(slots=True)
class _WiringBuilder:
    """Per-component accumulator used while building `ComponentWiring`."""

    triggers: dict[str, set[str]] = field(default_factory=dict)
    updated_by: dict[str, set[str]] = field(default_factory=dict)
    is_input: bool = False
    is_state: bool = False
    is_output: bool = False

    def to_wiring(self) -> ComponentWiring:
        return ComponentWiring(
            triggers=tuple(
                TriggerProp(on=prop, updates=tuple(sorted(targets)))
                for prop, targets in sorted(self.triggers.items())
            ),
            updated_by=tuple(
                UpdatedByProp(prop=prop, from_props=tuple(sorted(sources)))
                for prop, sources in sorted(self.updated_by.items())
            ),
            is_input=self.is_input,
            is_state=self.is_state,
            is_output=self.is_output,
        )


def component_wiring(
    callbacks: Sequence[Callback],
    *,
    mounted_ids: tuple[str, ...] = (),
) -> dict[str, ComponentWiring]:
    """Map component id -> how callbacks read and write it."""
    builders: defaultdict[str, _WiringBuilder] = defaultdict(_WiringBuilder)
    for callback in callbacks:
        _record_callback_wiring(callback, builders, mounted_ids=mounted_ids)
    return {cid: builder.to_wiring() for cid, builder in builders.items()}


def _matching_wiring_ids(raw_id: ComponentIdLike, mounted_ids: tuple[str, ...]) -> tuple[str, ...]:
    if not has_wildcard(raw_id):
        return (canonical_id(raw_id),)
    if not mounted_ids:
        return ()
    return tuple(cid for cid in mounted_ids if can_trigger_pattern(raw_id, cid))


def _record_callback_wiring(
    callback: Callback,
    builders: defaultdict[str, _WiringBuilder],
    *,
    mounted_ids: tuple[str, ...] = (),
) -> None:
    out_keys = tuple(out.key for out in callback.outputs)
    read_keys = tuple(ref.key for ref in chain(callback.inputs, callback.state))
    for ref in callback.inputs:
        for cid in _matching_wiring_ids(ref.id, mounted_ids):
            builder = builders[cid]
            builder.triggers.setdefault(ref.prop, set()).update(out_keys)
            builder.is_input = True
    for ref in callback.state:
        for cid in _matching_wiring_ids(ref.id, mounted_ids):
            builder = builders[cid]
            builder.triggers.setdefault(ref.prop, set()).update(out_keys)
            builder.is_state = True
    for out in callback.outputs:
        for cid in _matching_wiring_ids(out.id, mounted_ids):
            builder = builders[cid]
            builder.updated_by.setdefault(out.prop, set()).update(read_keys)
            builder.is_output = True


def snapshot(
    tree: Children,
    callbacks: Sequence[Callback],
    *,
    frontend: bool = False,
) -> NodeView:
    """Simplified page layout tree with input/output wiring marked."""
    mounted_ids = tuple(cid for cid, _ in iter_identified_nodes(tree))
    wiring = component_wiring(callbacks, mounted_ids=mounted_ids)
    # A page layout is always one root component, so the tree root is a NodeView.
    return cast("NodeView", _node_view(tree, wiring, frontend=frontend))


def _node_view(tree: Children, wiring: dict[str, ComponentWiring], *, frontend: bool) -> ViewTree:
    if isinstance(tree, ComponentNode):
        return _view_from_node(tree, wiring, frontend=frontend)
    if isinstance(tree, list):
        return [_node_view(child, wiring, frontend=frontend) for child in tree]
    return tree


def _view_from_node(
    node: ComponentNode, wiring: dict[str, ComponentWiring], *, frontend: bool
) -> NodeView:
    props = _kept_props(node, frontend=frontend)
    info = wiring.get(canonical_id(node.id)) if node.id is not None else None
    text = node.children if isinstance(node.children, str) else None
    child_views = (
        _node_view(node.children, wiring, frontend=frontend)
        if not isinstance(node.children, str)
        else None
    )
    return NodeView(
        type=node.type,
        id=node.id,
        text=text,
        props=props,
        triggers=info.triggers if info and (info.is_input or info.is_state) else (),
        updated_by=info.updated_by if info and info.is_output else (),
        children=child_views,
    )


def _kept_props(node: ComponentNode, *, frontend: bool) -> JsonObj:
    skipped = SKIP_PROPS if frontend else _SKIP_NON_FRONTEND_PROPS
    kept: JsonObj = {}
    for key, value in node.props.items():
        if key in skipped or value is None:
            continue
        simplified = extract_option_values(value)
        if _is_simple_value(simplified):
            kept[key] = simplified
        elif frontend and key in STYLE_PROPS:
            kept[key] = value
    return kept


def _is_simple_value(value: JsonValue) -> bool:
    if isinstance(value, _SCALAR_TYPES):
        return True
    return isinstance(value, list) and all(isinstance(item, _SCALAR_TYPES) for item in value)
