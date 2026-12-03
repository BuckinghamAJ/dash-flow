"""Typed models for everything that crosses a boundary.

Dash speaks untyped JSON. Everything arriving from it is parsed once, here,
into frozen models; everything after that is typed. See .pi/STANDARDS.md.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import NewType, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator

ComponentId = NewType("ComponentId", str)

type JsonValue = str | int | float | bool | None | list[JsonValue] | dict[str, JsonValue]
type JsonObj = dict[str, JsonValue]
type WildcardId = dict[str, JsonValue]
# A component's children: one node, a scalar (usually text), a plain JSON
# object, or a mixed list. JsonObj stays last so component dicts match the
# ComponentNode model first.
type Children = ComponentNode | str | int | float | bool | None | list[Children] | JsonObj


class ComponentNode(BaseModel):
    """One component of a layout tree.

    Parsed from Dash's layout JSON. The `children` prop is lifted out of
    `props` so the tree can be walked structurally.
    """

    model_config = ConfigDict(frozen=True)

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
        raise RuntimeError("component type and namespace must be strings")
    raw_props = raw.get("props")
    props = dict(raw_props) if isinstance(raw_props, dict) else {}
    component_id = props.pop("id", None)
    if component_id is not None and not isinstance(component_id, (str, dict)):
        raise RuntimeError("component id must be a string or a wildcard dict")
    children = props.pop("children", None)
    return ComponentNode(
        type=component_type,
        namespace=namespace,
        id=component_id,
        props=props,
        children=parse_tree(children),
    )


def iter_nodes(tree: Children) -> Iterator[ComponentNode]:
    """Every ComponentNode in a tree, depth-first."""
    if isinstance(tree, ComponentNode):
        yield tree
        yield from iter_nodes(tree.children)
        return
    if isinstance(tree, list):
        for child in tree:
            yield from iter_nodes(child)


class OutputRef(BaseModel):
    """One prop a callback writes."""

    model_config = ConfigDict(frozen=True)

    id: str
    prop: str

    def to_wire(self) -> JsonObj:
        """Shape Dash's callback endpoint expects for one output."""
        return {"id": self.id, "property": self.prop}


class InputRef(BaseModel):
    """One prop a callback reads, with the value passed to it."""

    # Dash's wire format calls this "property".
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    id: str | WildcardId
    prop: str = Field(alias="property")
    value: JsonValue = None

    @property
    def key(self) -> str:
        return f"{self.id}.{self.prop}" if isinstance(self.id, str) else "?"

    def to_wire(self) -> JsonObj:
        """Shape Dash's callback endpoint expects for one input/state."""
        return {"id": self.id, "property": self.prop, "value": self.value}


class CallbackSpec(BaseModel):
    """One registered callback, parsed from Dash's dependencies list.

    Dash's dependency dicts carry many more fields than we model; they are
    ignored rather than forbidden (`extra="ignore"`).
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    output: str
    inputs: list[InputRef]
    state: list[InputRef]
    clientside: bool = False

    @model_validator(mode="before")
    @classmethod
    def _read_flags(cls, data: object) -> object:
        if isinstance(data, dict):
            data = {**data, "clientside": data.get("clientside_function") is not None}
        return data

    @property
    def outputs(self) -> list[OutputRef]:
        return parse_output(self.output)

    @property
    def pattern_matching(self) -> bool:
        return any(not isinstance(ref.id, str) for ref in self.inputs + self.state)


@dataclass(frozen=True, slots=True)
class CallbackBody:
    """Request body for POST /_dash-update-component."""

    output: str
    inputs: tuple[InputRef, ...]
    state: tuple[InputRef, ...]
    changed_prop_ids: tuple[str, ...]

    def to_wire(self) -> JsonObj:
        outputs = [ref.to_wire() for ref in parse_output(self.output)]
        # Dash expects one dict for a single-output callback, a list otherwise.
        wire_outputs = cast(JsonValue, outputs[0] if len(outputs) == 1 else outputs)
        return {
            "output": self.output,
            "outputs": wire_outputs,
            "inputs": [ref.to_wire() for ref in self.inputs],
            "state": [ref.to_wire() for ref in self.state],
            "changedPropIds": list(self.changed_prop_ids),
        }


class CallbackResponse(BaseModel):
    """Result of one callback: {component_id: {prop: value}}."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    outputs: JsonObj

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


class HttpResponse(Protocol):
    """The part of Flask's test-client response we rely on."""

    @property
    def status_code(self) -> int: ...

    def get_json(self) -> JsonValue: ...

    def get_data(self, as_text: bool = False) -> str: ...


def parse_output(output: str) -> list[OutputRef]:
    """`"..a.children..b.figure.."` -> [OutputRef(a, children), OutputRef(b, figure)].

    Single outputs (`"a.children"`) become a one-element list.
    """
    # Splitting on ".." leaves a stray leading dot on segments that follow
    # the three-dot separator.
    parts = [p for p in (part.lstrip(".") for part in output.split("..")) if p]
    refs = []
    for part in parts:
        id_, _, prop = part.rpartition(".")
        refs.append(OutputRef(id=id_ or part, prop=prop or "children"))
    return refs
