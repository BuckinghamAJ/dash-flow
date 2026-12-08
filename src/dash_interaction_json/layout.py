"""Clean up the component tree and mark which components are inputs/outputs.

The raw layout is noisy (styles, class names, deep nesting). This module turns
it into small frozen views an agent can read at a glance, cross-referenced
with the callback graph so every component knows what it is wired to.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from itertools import chain
from typing import Literal, cast

from dash_interaction_json.errors import DijError, OptionsNotFoundError
from dash_interaction_json.load import AppSession
from dash_interaction_json.models import (
    CallbackSpec,
    Children,
    ComponentNode,
    JsonObj,
    JsonValue,
    WildcardId,
    children_to_json,
    iter_nodes,
)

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
class RoleInfo:
    """How the callback graph wires one component id."""

    triggers: tuple[TriggerProp, ...] = ()
    updated_by: tuple[UpdatedByProp, ...] = ()
    callbacks: tuple[str, ...] = ()
    updated_props: tuple[str, ...] = ()
    is_input: bool = False
    is_state: bool = False
    is_output: bool = False

    @property
    def role(self) -> str:
        if self.is_output:
            return "output" if not (self.is_input or self.is_state) else "input,output"
        if self.is_input:
            return "input"
        if self.is_state:
            return "state"
        return "static"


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


@dataclass(frozen=True, slots=True)
class RowView:
    """One simplified component in a flat snapshot."""

    id: str
    type: str
    role: str
    props: JsonObj = field(default_factory=dict)
    callbacks: tuple[str, ...] = ()
    updated_props: tuple[str, ...] = ()

    def to_json(self) -> JsonObj:
        out: JsonObj = {"id": self.id, "type": self.type, "role": self.role}
        out.update(self.props)
        if self.callbacks:
            out["callbacks"] = list(self.callbacks)
        if self.updated_props:
            out["updated_props"] = list(self.updated_props)
        return out


def _to_json_tree(tree: ViewTree) -> JsonValue:
    if isinstance(tree, NodeView):
        return tree.to_json()
    if isinstance(tree, list):
        return [_to_json_tree(child) for child in tree]
    return tree


@dataclass(slots=True)
class _RoleBuilder:
    """Mutable per-component accumulator used while building RoleInfo."""

    triggers: dict[str, set[str]] = field(default_factory=dict)
    updated_by: dict[str, set[str]] = field(default_factory=dict)
    callbacks: set[str] = field(default_factory=set)
    updated_props: set[str] = field(default_factory=set)
    inputs: set[str] = field(default_factory=set)
    states: set[str] = field(default_factory=set)
    outputs: set[str] = field(default_factory=set)

    def trigger_on(self, prop: str) -> set[str]:
        return self.triggers.setdefault(prop, set())

    def updated_from(self, prop: str) -> set[str]:
        return self.updated_by.setdefault(prop, set())

    def to_info(self) -> RoleInfo:
        return RoleInfo(
            triggers=tuple(
                TriggerProp(on=prop, updates=tuple(sorted(targets)))
                for prop, targets in sorted(self.triggers.items())
            ),
            updated_by=tuple(
                UpdatedByProp(prop=prop, from_props=tuple(sorted(sources)))
                for prop, sources in sorted(self.updated_by.items())
            ),
            callbacks=tuple(sorted(self.callbacks)),
            updated_props=tuple(sorted(self.updated_props)),
            is_input=bool(self.inputs),
            is_state=bool(self.states),
            is_output=bool(self.outputs),
        )


def roles(deps: list[CallbackSpec]) -> dict[str, RoleInfo]:
    """Map component id -> how callbacks read and write it."""
    builders: dict[str, _RoleBuilder] = {}

    def builder(id_: str) -> _RoleBuilder:
        return builders.setdefault(id_, _RoleBuilder())

    for dep in deps:
        reads = chain(
            ((ref, "inputs") for ref in dep.inputs),
            ((ref, "states") for ref in dep.state),
        )
        for ref, role in reads:
            if isinstance(ref.id, str):
                info = builder(ref.id)
                info.trigger_on(ref.prop).update(out.key for out in dep.outputs)
                info.callbacks.add(dep.output)
                (info.inputs if role == "inputs" else info.states).add(ref.prop)
        for out in dep.outputs:
            info = builder(out.id)
            info.updated_from(out.prop).update(
                ref.key for ref in chain(dep.inputs, dep.state) if isinstance(ref.id, str)
            )
            info.callbacks.add(dep.output)
            info.updated_props.add(out.prop)
            info.outputs.add(out.prop)

    return {id_: info.to_info() for id_, info in builders.items()}


def snapshot(
    tree: Children,
    deps: list[CallbackSpec],
    fmt: Literal["tree", "flat"] = "tree",
    *,
    frontend: bool = False,
) -> NodeView | list[RowView]:
    """Simplified page layout with input/output roles marked.

    fmt="tree": nested, mirrors the page. fmt="flat": one entry per
    component that has an id. frontend=True keeps style/class props.
    """
    role_map = roles(deps)
    if fmt == "flat":
        return list(_flat_rows(tree, role_map, frontend=frontend))
    # A page layout is always one component, so the tree root is a node.
    return cast("NodeView", _node_view(tree, role_map, frontend=frontend))


def _node_view(tree: Children, role_map: dict[str, RoleInfo], *, frontend: bool) -> ViewTree:
    if isinstance(tree, ComponentNode):
        return _view_from_node(tree, role_map, frontend=frontend)
    if isinstance(tree, list):
        return [_node_view(child, role_map, frontend=frontend) for child in tree]
    return tree


def _view_from_node(
    node: ComponentNode, role_map: dict[str, RoleInfo], *, frontend: bool
) -> NodeView:
    props = _kept_props(node, frontend=frontend)
    info = role_map.get(node.id) if isinstance(node.id, str) else None
    text = node.children if isinstance(node.children, str) else None
    child_views = (
        _node_view(node.children, role_map, frontend=frontend)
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
    skipped = SKIP_PROPS | (set() if frontend else STYLE_PROPS)
    kept: JsonObj = {}
    for key, value in node.props.items():
        if key in skipped or value is None:
            continue
        simplified = _simplify(value)
        if _simplifiable(simplified):
            kept[key] = simplified
        elif frontend and key in STYLE_PROPS:
            kept[key] = value
    return kept


def _simplifiable(value: JsonValue) -> bool:
    if isinstance(value, (str, int, float, bool)):
        return True
    return isinstance(value, list) and all(
        isinstance(item, (str, int, float, bool)) for item in value
    )


def _simplify(value: JsonValue) -> JsonValue:
    """Options like [{'label': ..., 'value': 'x'}] become ['x']."""
    if isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
        values = [item.get("value", item.get("label")) for item in value if isinstance(item, dict)]
        if all(item is not None for item in values):
            return values
    return value


def _flat_rows(
    tree: Children, role_map: dict[str, RoleInfo], *, frontend: bool
) -> Iterator[RowView]:
    for node in iter_nodes(tree):
        if not isinstance(node.id, str):
            continue
        info = role_map.get(node.id)
        yield RowView(
            id=node.id,
            type=node.type,
            role=info.role if info else "static",
            props=_kept_props(node, frontend=frontend),
            callbacks=info.callbacks if info else (),
            updated_props=info.updated_props if info else (),
        )


def fill_defaults(tree: Children, deps: list[CallbackSpec]) -> Children:
    """Make sure every prop a callback reads has a visible starting value.

    `n_clicks`-style props start at 0; anything else not set in the layout is
    reported by `dij health` instead of being shown.
    """
    return _fill(tree, _props_read_by_callbacks(deps))


def _props_read_by_callbacks(deps: list[CallbackSpec]) -> dict[str, frozenset[str]]:
    wanted: dict[str, set[str]] = {}
    for dep in deps:
        for ref in chain(dep.inputs, dep.state):
            if isinstance(ref.id, str):
                wanted.setdefault(ref.id, set()).add(ref.prop)
    return {id_: frozenset(props) for id_, props in wanted.items()}


def _fill(tree: Children, wanted: dict[str, frozenset[str]]) -> Children:
    if isinstance(tree, list):
        return [_fill(child, wanted) for child in tree]
    if not isinstance(tree, ComponentNode):
        return tree
    props = tree.props
    if isinstance(tree.id, str) and tree.id in wanted:
        missing = {prop: 0 for prop in wanted[tree.id] if prop not in props and prop == "n_clicks"}
        props = {**props, **missing}
    return tree.model_copy(update={"props": props, "children": _fill(tree.children, wanted)})


def props_from_tree(tree: Children) -> dict[str, JsonObj]:
    """id -> props (including serialized children) for every component in a tree."""
    props_by_id: dict[str, JsonObj] = {}
    for node in iter_nodes(tree):
        if isinstance(node.id, str) and node.id not in props_by_id:
            props = dict(node.props)
            if node.children is not None:
                props["children"] = children_to_json(node.children)
            props_by_id[node.id] = props
    return props_by_id


def _merge_props(target: dict[str, JsonObj], tree: Children) -> None:
    for id_, props in props_from_tree(tree).items():
        target.setdefault(id_, props)


def component_props(session: AppSession, *, path: str | None = None) -> dict[str, JsonObj]:
    """id -> props for every component on `path` (or every page when `path` is None)."""
    props_by_id: dict[str, JsonObj] = {}
    if path is not None:
        _merge_props(props_by_id, session.page_layout(path))
        if session.is_multi_page():
            _merge_props(props_by_id, session.raw_layout(path))
        return props_by_id
    for page_path in session.all_page_paths():
        try:
            tree = session.page_layout(page_path)
        except DijError:
            continue
        _merge_props(props_by_id, tree)
    if session.is_multi_page():
        _merge_props(props_by_id, session.raw_layout("/"))
    return props_by_id


def options_for(id_: str, prop: str, props_by_id: Mapping[str, JsonObj]) -> list[JsonValue]:
    """Allowed values for an input, from its options/values prop."""
    props = props_by_id.get(id_, {})
    raw = props.get("options", props.get("values")) if prop == "value" else props.get(prop)
    if not isinstance(raw, list) or not raw:
        raise OptionsNotFoundError(f"no options known for {id_}.{prop}")
    values = _simplify(raw)
    if not isinstance(values, list) or any(item is None for item in values):
        raise OptionsNotFoundError(f"could not read options for {id_}.{prop}")
    return values
