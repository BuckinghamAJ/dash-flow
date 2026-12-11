"""Clean up the component tree and mark which components are inputs/outputs.

The raw layout is noisy (styles, class names, deep nesting). This module turns
it into small frozen views an agent can read at a glance, cross-referenced
with the callback graph so every component knows what it is wired to.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from itertools import chain
from typing import Literal, cast

from dash_flow.errors import DashFlowError, OptionsNotFoundError
from dash_flow.load import AppSession
from dash_flow.models import (
    CallbackSpec,
    Children,
    ComponentNode,
    JsonObj,
    JsonValue,
    WildcardId,
    children_to_json,
    iter_nodes,
)
from dash_flow.pattern import (
    ComponentIdLike,
    canonical_id,
    has_wildcard,
    matches_trigger_template,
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
    is_input: bool = False
    is_state: bool = False
    is_output: bool = False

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
            is_input=self.is_input,
            is_state=self.is_state,
            is_output=self.is_output,
        )


def roles(
    deps: list[CallbackSpec],
    *,
    mounted_ids: tuple[str, ...] = (),
) -> dict[str, RoleInfo]:
    """Map component id -> how callbacks read and write it."""
    builders: defaultdict[str, _RoleBuilder] = defaultdict(_RoleBuilder)
    for dep in deps:
        _record_dep_roles(dep, builders, mounted_ids=mounted_ids)
    return {id_: info.to_info() for id_, info in builders.items()}


def _matching_role_ids(raw_id: ComponentIdLike, mounted_ids: tuple[str, ...]) -> tuple[str, ...]:
    if not has_wildcard(raw_id):
        return (canonical_id(raw_id),)
    if not mounted_ids:
        return ()
    return tuple(cid for cid in mounted_ids if matches_trigger_template(raw_id, cid))


def _record_dep_roles(
    dep: CallbackSpec,
    builders: defaultdict[str, _RoleBuilder],
    *,
    mounted_ids: tuple[str, ...] = (),
) -> None:
    dep_outputs = dep.output_refs
    out_keys = tuple(out.key for out in dep_outputs)
    read_keys = tuple(ref.key for ref in chain(dep.inputs, dep.state))
    for ref in dep.inputs:
        for cid in _matching_role_ids(ref.id, mounted_ids):
            info = builders[cid]
            info.trigger_on(ref.prop).update(out_keys)
            info.callbacks.add(dep.output)
            info.is_input = True
    for ref in dep.state:
        for cid in _matching_role_ids(ref.id, mounted_ids):
            info = builders[cid]
            info.trigger_on(ref.prop).update(out_keys)
            info.callbacks.add(dep.output)
            info.is_state = True
    for out in dep_outputs:
        for cid in _matching_role_ids(out.id, mounted_ids):
            info = builders[cid]
            info.updated_from(out.prop).update(read_keys)
            info.callbacks.add(dep.output)
            info.updated_props.add(out.prop)
            info.is_output = True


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
    mounted_ids = tuple(canonical_id(node.id) for node in iter_nodes(tree) if node.id is not None)
    role_map = roles(deps, mounted_ids=mounted_ids)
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
    info = role_map.get(canonical_id(node.id)) if node.id is not None else None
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
    skipped = SKIP_PROPS if frontend else _SKIP_NON_FRONTEND_PROPS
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
    if isinstance(value, _SCALAR_TYPES):
        return True
    return isinstance(value, list) and all(isinstance(item, _SCALAR_TYPES) for item in value)


def _simplify(value: JsonValue) -> JsonValue:
    """Options like [{'label': ..., 'value': 'x'}] become ['x']."""
    if isinstance(value, list) and value and isinstance(value[0], dict):
        values: list[JsonValue] = []
        for item in value:
            if not isinstance(item, dict):
                return value
            extracted = item.get("value", item.get("label"))
            if extracted is None:
                return value
            values.append(extracted)
        return values
    return value


def _flat_rows(
    tree: Children, role_map: dict[str, RoleInfo], *, frontend: bool
) -> Iterator[RowView]:
    for node in iter_nodes(tree):
        if node.id is None:
            continue
        cid = canonical_id(node.id)
        info = role_map.get(cid)
        yield RowView(
            id=cid,
            type=node.type,
            role=info.role if info else "static",
            props=_kept_props(node, frontend=frontend),
            callbacks=info.callbacks if info else (),
            updated_props=info.updated_props if info else (),
        )


def fill_defaults(tree: Children, deps: list[CallbackSpec]) -> Children:
    """Make sure every prop a callback reads has a visible starting value.

    `n_clicks`-style props start at 0; anything else not set in the layout is
    reported by `dash-flow health` instead of being shown.
    """
    wanted = _props_read_by_callbacks(deps)
    wildcard_n_clicks = tuple(
        ref.id
        for dep in deps
        for ref in chain(dep.inputs, dep.state)
        if ref.prop == "n_clicks" and has_wildcard(ref.id)
    )
    if not wanted and not wildcard_n_clicks:
        return tree
    return _fill(tree, wanted, wildcard_n_clicks)


def _props_read_by_callbacks(deps: list[CallbackSpec]) -> dict[str, frozenset[str]]:
    wanted: dict[str, set[str]] = {}
    for dep in deps:
        for ref in chain(dep.inputs, dep.state):
            if ref.prop == "n_clicks" and not has_wildcard(ref.id):
                wanted.setdefault(canonical_id(ref.id), set()).add(ref.prop)
    return {id_: frozenset(props) for id_, props in wanted.items()}


def _wants_n_clicks(
    cid: str,
    wanted: dict[str, frozenset[str]],
    wildcard_n_clicks: tuple[str | WildcardId, ...],
) -> bool:
    if cid in wanted and "n_clicks" in wanted[cid]:
        return True
    return any(matches_trigger_template(tpl, cid) for tpl in wildcard_n_clicks)


def _fill(
    tree: Children,
    wanted: dict[str, frozenset[str]],
    wildcard_n_clicks: tuple[str | WildcardId, ...] = (),
) -> Children:
    if isinstance(tree, list):
        updated = [_fill(child, wanted, wildcard_n_clicks) for child in tree]
        if all(new is old for new, old in zip(updated, tree, strict=True)):
            return tree
        return updated
    if not isinstance(tree, ComponentNode):
        return tree
    props = tree.props
    props_changed = False
    if (
        tree.id is not None
        and "n_clicks" not in props
        and _wants_n_clicks(canonical_id(tree.id), wanted, wildcard_n_clicks)
    ):
        props = {**props, "n_clicks": 0}
        props_changed = True
    new_children = _fill(tree.children, wanted, wildcard_n_clicks)
    if not props_changed and new_children is tree.children:
        return tree
    return ComponentNode.model_construct(
        type=tree.type,
        namespace=tree.namespace,
        id=tree.id,
        props=props,
        children=new_children,
    )


def props_from_tree(tree: Children) -> dict[str, JsonObj]:
    """id -> props (including serialized children) for every component in a tree."""
    return props_from_trees((tree,))


def props_from_trees(trees: Iterable[Children]) -> dict[str, JsonObj]:
    """id -> props (including serialized children) across multiple component trees."""
    props_by_id: dict[str, JsonObj] = {}
    for tree in trees:
        for node in iter_nodes(tree):
            if node.id is None:
                continue
            cid = canonical_id(node.id)
            if cid not in props_by_id:
                props = dict(node.props)
                if node.children is not None:
                    props["children"] = children_to_json(node.children)
                props_by_id[cid] = props
    return props_by_id


def component_props(session: AppSession, *, path: str | None = None) -> dict[str, JsonObj]:
    """id -> props for every component on `path` (or every page when `path` is None)."""
    trees: list[Children] = []
    if path is not None:
        trees.append(session.page_layout(path))
        if session.is_multi_page():
            trees.append(session.raw_layout(path))
        return props_from_trees(trees)
    for page_path in session.all_page_paths():
        try:
            trees.append(session.page_layout(page_path))
        except DashFlowError:
            continue
    if session.is_multi_page():
        trees.append(session.raw_layout("/"))
    return props_from_trees(trees)


def options_for(id_: str, prop: str, props_by_id: Mapping[str, JsonObj]) -> list[JsonValue]:
    """Allowed values for an input, from its options/values prop."""
    cid = canonical_id(id_)
    props = props_by_id.get(cid, {})
    raw = props.get("options", props.get("values")) if prop == "value" else props.get(prop)
    if not isinstance(raw, list) or not raw:
        raise OptionsNotFoundError(f"no options known for {cid}.{prop}")
    values = _simplify(raw)
    if not isinstance(values, list) or not all(isinstance(item, _SCALAR_TYPES) for item in values):
        raise OptionsNotFoundError(f"could not read options for {cid}.{prop}")
    return values
