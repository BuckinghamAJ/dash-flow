"""Typed models for everything that crosses a boundary.

Dash speaks untyped JSON. Everything arriving from it is parsed once, here,
into frozen models; everything after that is typed.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from functools import lru_cache
from itertools import chain
from typing import NewType

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from dash_flow.errors import ParseError
from dash_flow.pattern import (
    WILDCARD_MATCH_ONLY,
    WILDCARD_MULTI,
    ComponentIdLike,
    JsonObj,
    JsonValue,
    WildcardId,
    canonical_id,
    has_wildcard,
    matches_trigger_template,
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


def iter_identified_nodes(tree: Children) -> Iterator[tuple[str, ComponentNode]]:
    """Every `(canonical_id, ComponentNode)` pair for nodes that have an `id`."""
    for node in iter_nodes(tree):
        if node.id is not None:
            yield canonical_id(node.id), node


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

    def template_inputs(self) -> tuple[tuple[ComponentIdLike, str], ...]:
        """`(input_id, prop)` pairs in callback input order."""
        return tuple((ref.id, ref.prop) for ref in self.inputs)

    def match_templates(self) -> tuple[ComponentIdLike, ...]:
        """Component ID templates containing `MATCH` wildcards."""
        return tuple(
            item_id
            for item_id in chain(
                (out.id for out in self._outputs),
                (ref.id for ref in self.inputs),
                (ref.id for ref in self.state),
            )
            if has_wildcard(item_id, WILDCARD_MATCH_ONLY)
        )


@dataclass(frozen=True, slots=True)
class WildcardCallbackEntry:
    """Precomputed metadata for a pattern-matching callback in `CallbackIndex`."""

    dep_idx: int
    dep: CallbackSpec
    template_inputs: tuple[tuple[ComponentIdLike, str], ...]
    match_templates: tuple[ComponentIdLike, ...]
    multi_input_ids: tuple[ComponentIdLike, ...]


@dataclass(frozen=True, slots=True)
class CallbackIndex:
    """Pre-indexed callback trigger, mount, and state lookup tables for an `AppSession`."""

    trigger_index: Mapping[tuple[str, str], tuple[tuple[int, CallbackSpec], ...]]
    wildcard_by_prop: Mapping[str, tuple[WildcardCallbackEntry, ...]]
    mount_index: Mapping[str, tuple[tuple[int, CallbackSpec], ...]]
    wildcard_mount_deps: tuple[WildcardCallbackEntry, ...]
    multi_wildcard_deps: tuple[WildcardCallbackEntry, ...]
    state_keys: frozenset[tuple[str, str]]
    wildcard_state_by_prop: Mapping[str, tuple[ComponentIdLike, ...]]

    @staticmethod
    def from_deps(deps: tuple[CallbackSpec, ...]) -> CallbackIndex:
        """Build a `CallbackIndex` in a single pass over registered callbacks."""
        trigger_buckets: dict[tuple[str, str], list[tuple[int, CallbackSpec]]] = {}
        wildcard_by_prop: dict[str, list[WildcardCallbackEntry]] = {}
        mount_buckets: dict[str, list[tuple[int, CallbackSpec]]] = {}
        wildcard_mount: list[WildcardCallbackEntry] = []
        multi_wildcard: list[WildcardCallbackEntry] = []
        state_keys: set[tuple[str, str]] = set()
        wildcard_state: dict[str, list[ComponentIdLike]] = {}

        for idx, dep in enumerate(deps):
            _index_state_refs(dep, state_keys, wildcard_state)
            if dep.pattern_matching:
                _index_wildcard_dep(idx, dep, wildcard_by_prop, wildcard_mount, multi_wildcard)
            else:
                _index_non_wildcard_dep(idx, dep, trigger_buckets, mount_buckets)

        return CallbackIndex(
            trigger_index={k: tuple(v) for k, v in trigger_buckets.items()},
            wildcard_by_prop={k: tuple(v) for k, v in wildcard_by_prop.items()},
            mount_index={k: tuple(v) for k, v in mount_buckets.items()},
            wildcard_mount_deps=tuple(wildcard_mount),
            multi_wildcard_deps=tuple(multi_wildcard),
            state_keys=frozenset(state_keys),
            wildcard_state_by_prop={k: tuple(v) for k, v in wildcard_state.items()},
        )

    def is_trigger(self, cid: str, prop: str) -> bool:
        """Whether `(cid, prop)` can trigger any registered callback."""
        if (cid, prop) in self.trigger_index:
            return True
        return any(
            tpl_prop == prop and matches_trigger_template(tpl_id, cid)
            for entry in self.wildcard_by_prop.get(prop, ())
            for tpl_id, tpl_prop in entry.template_inputs
        )

    def is_state(self, cid: str, prop: str) -> bool:
        """Whether `(cid, prop)` is read as `State` by any registered callback."""
        if (cid, prop) in self.state_keys:
            return True
        return any(
            matches_trigger_template(tpl_id, cid)
            for tpl_id in self.wildcard_state_by_prop.get(prop, ())
        )

    def triggered_by(self, cid: str, prop: str) -> list[CallbackSpec]:
        """Every callback that fires when `(cid, prop)` changes, in registration order."""
        matched: dict[int, CallbackSpec] = {
            idx: dep for idx, dep in self.trigger_index.get((cid, prop), ())
        }
        for entry in self.wildcard_by_prop.get(prop, ()):
            if any(
                tpl_prop == prop and matches_trigger_template(tpl_id, cid)
                for tpl_id, tpl_prop in entry.template_inputs
            ):
                matched.setdefault(entry.dep_idx, entry.dep)
        return [matched[idx] for idx in sorted(matched)]


def _index_state_refs(
    dep: CallbackSpec,
    state_keys: set[tuple[str, str]],
    wildcard_state: dict[str, list[ComponentIdLike]],
) -> None:
    for ref in dep.state:
        if has_wildcard(ref.id):
            wildcard_state.setdefault(ref.prop, []).append(ref.id)
        else:
            state_keys.add((canonical_id(ref.id), ref.prop))


def _index_non_wildcard_dep(
    idx: int,
    dep: CallbackSpec,
    trigger_buckets: dict[tuple[str, str], list[tuple[int, CallbackSpec]]],
    mount_buckets: dict[str, list[tuple[int, CallbackSpec]]],
) -> None:
    seen_keys: set[tuple[str, str]] = set()
    seen_ids: set[str] = set()
    for ref in dep.inputs:
        cid = canonical_id(ref.id)
        key = (cid, ref.prop)
        if key not in seen_keys:
            seen_keys.add(key)
            trigger_buckets.setdefault(key, []).append((idx, dep))
        if (
            not dep.prevent_initial_call
            and "_pages_content" not in dep.output
            and cid not in seen_ids
        ):
            seen_ids.add(cid)
            mount_buckets.setdefault(cid, []).append((idx, dep))


def _index_wildcard_dep(
    idx: int,
    dep: CallbackSpec,
    wildcard_by_prop: dict[str, list[WildcardCallbackEntry]],
    wildcard_mount: list[WildcardCallbackEntry],
    multi_wildcard: list[WildcardCallbackEntry],
) -> None:
    entry = WildcardCallbackEntry(
        dep_idx=idx,
        dep=dep,
        template_inputs=dep.template_inputs(),
        match_templates=dep.match_templates(),
        multi_input_ids=tuple(ref.id for ref in dep.inputs if has_wildcard(ref.id, WILDCARD_MULTI)),
    )
    seen_props: set[str] = set()
    for ref in dep.inputs:
        if ref.prop not in seen_props:
            seen_props.add(ref.prop)
            wildcard_by_prop.setdefault(ref.prop, []).append(entry)
    if "_pages_content" in dep.output:
        return
    if not dep.prevent_initial_call:
        wildcard_mount.append(entry)
    if entry.multi_input_ids:
        multi_wildcard.append(entry)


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
