"""Dash component tree representation, wire serialization, and prop extraction."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field

from dash_flow.errors import OptionsNotFoundError, ParseError
from dash_flow.parse import JsonObj, JsonValue, WildcardId, canonical_id

type Children = ComponentNode | str | int | float | bool | list[Children] | JsonObj | None

_SCALAR_TYPES = (str, int, float, bool)


@dataclass(frozen=True, slots=True)
class ComponentNode:
    """One component of a layout tree.

    The `children` prop is lifted out of `props` so the tree can be walked
    structurally.
    """

    type: str
    namespace: str
    id: str | WildcardId | None = None
    props: JsonObj = field(default_factory=dict)
    children: Children = None


def parse_tree(raw: JsonValue) -> Children:
    """Turn raw Dash layout JSON into a typed component tree."""
    if isinstance(raw, list):
        return [parse_tree(item) for item in raw]
    if isinstance(raw, dict) and "type" in raw and "namespace" in raw:
        return parse_component(raw)
    return raw


def parse_component(raw: JsonObj) -> ComponentNode:
    """Parse one Dash component JSON dict into a `ComponentNode`."""
    component_type = raw["type"]
    namespace = raw["namespace"]
    if not isinstance(component_type, str) or not isinstance(namespace, str):
        raise ParseError("component type and namespace must be strings")
    raw_props = raw.get("props")
    props = dict(raw_props) if isinstance(raw_props, dict) else {}
    component_id = props.pop("id", None)
    if component_id is not None and not isinstance(component_id, (str, dict)):
        raise ParseError("component id must be a string or a wildcard dict")
    children = props.pop("children", None)
    return ComponentNode(
        type=component_type,
        namespace=namespace,
        id=component_id,
        props=props,
        children=parse_tree(children),
    )


def component_to_json(node: ComponentNode) -> JsonObj:
    """Serialize a `ComponentNode` back to Dash wire JSON."""
    props: JsonObj = dict(node.props)
    if node.id is not None:
        props["id"] = node.id
    if node.children is not None:
        props["children"] = children_to_json(node.children)
    return {"type": node.type, "namespace": node.namespace, "props": props}


def children_to_json(tree: Children) -> JsonValue:
    """Serialize a parsed `Children` tree back to Dash wire JSON."""
    if isinstance(tree, ComponentNode):
        return component_to_json(tree)
    if isinstance(tree, list):
        return [children_to_json(child) for child in tree]
    return tree


def iter_nodes(tree: Children) -> Iterator[ComponentNode]:
    """Every `ComponentNode` in a tree, depth-first."""
    stack: list[Children] = [tree]
    while stack:
        current = stack.pop()
        if isinstance(current, ComponentNode):
            yield current
            if current.children is not None:
                stack.append(current.children)
        elif isinstance(current, list):
            stack.extend(reversed(current))


def iter_identified_nodes(tree: Children) -> Iterator[tuple[str, ComponentNode]]:
    """Every `(canonical_id, ComponentNode)` pair for nodes that have an `id`."""
    for node in iter_nodes(tree):
        if node.id is not None:
            yield canonical_id(node.id), node


def extract_props(trees: Iterable[Children]) -> dict[str, JsonObj]:
    """Build `{component_id: props}` (including serialized children) across trees."""
    page_props: dict[str, JsonObj] = {}
    for tree in trees:
        for cid, node in iter_identified_nodes(tree):
            if cid not in page_props:
                props = dict(node.props)
                if node.children is not None:
                    props["children"] = children_to_json(node.children)
                page_props[cid] = props
    return page_props


def extract_option_values(value: JsonValue) -> JsonValue:
    """Turn `[{'label': ..., 'value': 'x'}]` into `['x']`, returning other values unchanged."""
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


def options_for(component_id: str, prop: str, page_props: Mapping[str, JsonObj]) -> list[JsonValue]:
    """Allowed values for an input, from its `options` or `values` prop."""
    cid = canonical_id(component_id)
    props = page_props.get(cid, {})
    raw = props.get("options", props.get("values")) if prop == "value" else props.get(prop)
    if not isinstance(raw, list) or not raw:
        raise OptionsNotFoundError(f"no options known for {cid}.{prop}")
    values = extract_option_values(raw)
    if not isinstance(values, list) or not all(isinstance(item, _SCALAR_TYPES) for item in values):
        raise OptionsNotFoundError(f"could not read options for {cid}.{prop}")
    return values
