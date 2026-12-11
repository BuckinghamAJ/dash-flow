"""Typed models for everything that crosses a boundary.

Dash speaks untyped JSON. Everything arriving from it is parsed once, here,
into frozen models; everything after that is typed.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from itertools import chain
from typing import NewType

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from dash_flow.errors import ParseError
from dash_flow.pattern import (
    JsonObj,
    JsonValue,
    WildcardId,
    canonical_id,
    has_wildcard,
    split_output_string,
    wire_id,
)

ComponentId = NewType("ComponentId", str)

type Children = ComponentNode | str | int | float | bool | list[Children] | JsonObj | None


class ComponentNode(BaseModel):
    """One component of a layout tree.

    Parsed from Dash's layout JSON. The `children` prop is lifted out of
    `props` so the tree can be walked structurally.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    type: str
    namespace: str
    id: ComponentId | WildcardId | None = None
    props: JsonObj = Field(default_factory=dict)
    children: Children = None


def parse_tree(raw: JsonValue) -> Children:
    """Turn raw layout JSON into a typed tree.

    Parsed by hand instead of a pydantic union: a union of ComponentNode and
    JsonObj cannot tell a component dict from a plain JSON object reliably.
    """
    if isinstance(raw, list):
        return [parse_tree(item) for item in raw]
    if isinstance(raw, dict) and "type" in raw and "namespace" in raw:
        return parse_component(raw)
    return raw


def parse_component(raw: JsonObj) -> ComponentNode:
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
    typed_id: ComponentId | WildcardId | None = (
        ComponentId(component_id) if isinstance(component_id, str) else component_id
    )
    return ComponentNode.model_construct(
        type=component_type,
        namespace=namespace,
        id=typed_id,
        props=props,
        children=parse_tree(children),
    )


def iter_nodes(tree: Children) -> Iterator[ComponentNode]:
    """Every ComponentNode in a tree, depth-first."""
    stack: list[Children] = [tree]
    while stack:
        current = stack.pop()
        if isinstance(current, ComponentNode):
            yield current
            if current.children is not None:
                stack.append(current.children)
        elif isinstance(current, list):
            stack.extend(reversed(current))


class OutputRef(BaseModel):
    """One prop a callback writes."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    prop: str

    @property
    def key(self) -> str:
        return f"{self.id}.{self.prop}"

    def to_wire(self) -> JsonObj:
        """Shape Dash's callback endpoint expects for one output."""
        return {"id": wire_id(self.id), "property": self.prop}


class PropRef(BaseModel):
    """One prop a callback reads (an Input or a State), with the value
    passed to it when the callback runs."""

    # Dash's wire format calls this "property".
    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    id: str | WildcardId
    prop: str = Field(alias="property")
    value: JsonValue = None

    @property
    def key(self) -> str:
        return f"{canonical_id(self.id)}.{self.prop}"

    def to_wire(self) -> JsonObj:
        """Shape Dash's callback endpoint expects for one input/state."""
        return {"id": wire_id(self.id), "property": self.prop, "value": self.value}


class CallbackSpec(BaseModel):
    """One registered callback, parsed from Dash's dependencies list.

    Dash's dependency dicts carry many more fields than we model; they are
    ignored rather than forbidden (`extra="ignore"`).
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    output: str
    inputs: list[PropRef]
    state: list[PropRef]
    clientside: bool = False
    prevent_initial_call: bool = False
    _outputs: tuple[OutputRef, ...] = PrivateAttr(default=())
    _pattern_matching: bool = PrivateAttr(default=False)

    def model_post_init(self, _context: object, /) -> None:
        # Internal precomputation cache on frozen model to avoid reparsing output strings.
        outputs = _parse_output_tuple(self.output)
        object.__setattr__(self, "_outputs", outputs)
        object.__setattr__(
            self,
            "_pattern_matching",
            any(has_wildcard(ref.id) for ref in chain(self.inputs, self.state))
            or any(has_wildcard(out.id) for out in outputs),
        )

    @model_validator(mode="before")
    @classmethod
    def _read_flags(cls, data: object) -> object:
        if isinstance(data, dict):
            data = {**data, "clientside": data.get("clientside_function") is not None}
        return data

    @property
    def output_refs(self) -> tuple[OutputRef, ...]:
        return self._outputs

    @property
    def outputs(self) -> list[OutputRef]:
        return list(self._outputs)

    @property
    def pattern_matching(self) -> bool:
        return self._pattern_matching


type WireInput = PropRef | tuple[PropRef, ...]
type WireOutput = OutputRef | tuple[OutputRef, ...]


def _wire_input(item: WireInput) -> JsonValue:
    if isinstance(item, PropRef):
        return item.to_wire()
    return [sub.to_wire() for sub in item]


def _wire_output(item: WireOutput) -> JsonValue:
    if isinstance(item, OutputRef):
        return item.to_wire()
    return [sub.to_wire() for sub in item]


@dataclass(frozen=True, slots=True)
class CallbackBody:
    """Request body for POST /_dash-update-component."""

    output: str
    inputs: tuple[WireInput, ...]
    state: tuple[WireInput, ...]
    changed_prop_ids: tuple[str, ...]
    outputs: tuple[WireOutput, ...] | None = None

    def to_wire(self) -> JsonObj:
        resolved = self.outputs if self.outputs is not None else _parse_output_tuple(self.output)
        outputs = [_wire_output(ref) for ref in resolved]
        # Dash expects one dict (or list for single ALL) for single-output, list otherwise.
        wire_outputs = outputs[0] if len(outputs) == 1 else outputs
        return {
            "output": self.output,
            "outputs": wire_outputs,
            "inputs": [_wire_input(ref) for ref in self.inputs],
            "state": [_wire_input(ref) for ref in self.state],
            "changedPropIds": list(self.changed_prop_ids),
        }


class CallbackResponse(BaseModel):
    """Result of one callback: {component_id: {prop: value}}."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    outputs: JsonObj = Field(default_factory=dict)
    prevented: bool = False

    @model_validator(mode="before")
    @classmethod
    def _unwrap_response(cls, data: object) -> object:
        # Dash wraps results in {"multi": True, "response": {...}}.
        if isinstance(data, dict) and "response" in data:
            data = {"outputs": data["response"]}
        return data


@dataclass(frozen=True, slots=True)
class PageInfo:
    """One registered page."""

    path: str
    module: str
    title: str | None


@lru_cache(maxsize=512)
def _parse_output_tuple(output: str) -> tuple[OutputRef, ...]:
    return tuple(
        OutputRef.model_construct(id=id_, prop=prop) for id_, prop in split_output_string(output)
    )


def parse_output(output: str) -> list[OutputRef]:
    """`"..a.children..b.figure.."` -> [OutputRef(a, children), OutputRef(b, figure)].

    Single outputs (`"a.children"`) become a one-element list. Strips any
    `allow_duplicate=True` `@hash` suffix from the property name.
    """
    return list(_parse_output_tuple(output))


def component_to_json(node: ComponentNode) -> JsonObj:
    """Serialize a ComponentNode back to Dash wire JSON."""
    props: JsonObj = dict(node.props)
    if node.id is not None:
        props["id"] = node.id
    if node.children is not None:
        props["children"] = children_to_json(node.children)
    return {"type": node.type, "namespace": node.namespace, "props": props}


def children_to_json(tree: Children) -> JsonValue:
    """Serialize a parsed Children tree back to Dash wire JSON."""
    if isinstance(tree, ComponentNode):
        return component_to_json(tree)
    if isinstance(tree, list):
        return [children_to_json(child) for child in tree]
    return tree
