"""Typed Dash callback and page models."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from itertools import chain

from pydantic import BaseModel, ConfigDict, model_validator

from dash_flow.errors import ParseError
from dash_flow.parse import (
    ComponentIdLike,
    JsonObj,
    JsonValue,
    WildcardId,
    WildcardKind,
    canonical_id,
    has_wildcard,
    split_output_string,
    wire_id,
)


@dataclass(frozen=True, slots=True)
class OutputRef:
    """One prop a callback writes."""

    id: str
    prop: str

    @property
    def key(self) -> str:
        return f"{self.id}.{self.prop}"

    def to_wire(self) -> JsonObj:
        """Shape Dash's callback endpoint expects for one output."""
        return {"id": wire_id(self.id), "property": self.prop}


@dataclass(frozen=True, slots=True)
class PropRef:
    """One prop a callback reads (an Input or a State), with its runtime value."""

    id: str | WildcardId
    prop: str
    value: JsonValue = None

    @staticmethod
    def from_wire(raw: Mapping[str, JsonValue]) -> PropRef:
        """Construct a PropRef from Dash's dependency JSON (`property` or `prop`)."""
        raw_id = raw.get("id")
        if not isinstance(raw_id, (str, dict)):
            raise ParseError(f"callback ref id must be string or dict, got {raw_id!r}")
        raw_prop = raw.get("property", raw.get("prop"))
        if not isinstance(raw_prop, str):
            raise ParseError(f"callback ref property must be string, got {raw_prop!r}")
        return PropRef(id=raw_id, prop=raw_prop, value=raw.get("value"))

    @property
    def key(self) -> str:
        return f"{canonical_id(self.id)}.{self.prop}"

    def to_wire(self) -> JsonObj:
        """Shape Dash's callback endpoint expects for one input or state."""
        return {"id": wire_id(self.id), "property": self.prop, "value": self.value}


def parse_outputs(output: str) -> tuple[OutputRef, ...]:
    """`"..a.children..b.figure.."` -> `(OutputRef(a, children), OutputRef(b, figure))`."""
    return tuple(OutputRef(id=id_, prop=prop) for id_, prop in split_output_string(output))


class Callback(BaseModel):
    """One registered callback, parsed at the `/_dash-dependencies` boundary.

    Dash's dependency dicts carry unmodeled fields that are ignored (`extra="ignore"`).
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    output: str
    inputs: tuple[PropRef, ...]
    state: tuple[PropRef, ...]
    outputs: tuple[OutputRef, ...] = ()
    clientside: bool = False
    prevent_initial_call: bool = False
    pattern_matching: bool = False

    @model_validator(mode="before")
    @classmethod
    def _from_dash_dependency(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        raw_inputs = data.get("inputs", ())
        raw_state = data.get("state", ())
        inputs = tuple(
            item if isinstance(item, PropRef) else PropRef.from_wire(item) for item in raw_inputs
        )
        state = tuple(
            item if isinstance(item, PropRef) else PropRef.from_wire(item) for item in raw_state
        )
        output_str = data.get("output", "")
        outputs = parse_outputs(output_str) if isinstance(output_str, str) else ()
        pattern_matching = any(has_wildcard(ref.id) for ref in chain(inputs, state)) or any(
            has_wildcard(out.id) for out in outputs
        )
        return {
            **data,
            "inputs": inputs,
            "state": state,
            "outputs": outputs,
            "clientside": data.get("clientside_function") is not None,
            "pattern_matching": pattern_matching,
        }

    def template_inputs(self) -> tuple[tuple[ComponentIdLike, str], ...]:
        """`(input_id, prop)` pairs in callback input order."""
        return tuple((ref.id, ref.prop) for ref in self.inputs)

    def match_templates(self) -> tuple[ComponentIdLike, ...]:
        """Component ID templates containing `MATCH` wildcards."""
        return tuple(
            item_id
            for item_id in chain(
                (out.id for out in self.outputs),
                (ref.id for ref in self.inputs),
                (ref.id for ref in self.state),
            )
            if has_wildcard(item_id, (WildcardKind.MATCH,))
        )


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
class CallbackRequest:
    """Request body for POST /_dash-update-component."""

    output: str
    inputs: tuple[WireInput, ...]
    state: tuple[WireInput, ...]
    changed_prop_ids: tuple[str, ...]
    outputs: tuple[WireOutput, ...] | None = None

    def to_wire(self) -> JsonObj:
        resolved = self.outputs if self.outputs is not None else parse_outputs(self.output)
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


@dataclass(frozen=True, slots=True)
class CallbackResponse:
    """Result of one callback: `{component_id: {prop: value}}`."""

    outputs: JsonObj = field(default_factory=dict)
    prevented: bool = False

    @staticmethod
    def from_wire(raw: JsonValue) -> CallbackResponse:
        """Parse Dash's `/_dash-update-component` JSON response."""
        if not isinstance(raw, dict):
            raise ParseError("callback response must be a JSON object")
        response_data = raw.get("response")
        if isinstance(response_data, dict):
            return CallbackResponse(outputs=response_data, prevented=False)
        outputs = raw.get("outputs")
        if isinstance(outputs, dict):
            return CallbackResponse(outputs=outputs, prevented=bool(raw.get("prevented", False)))
        return CallbackResponse(outputs={}, prevented=bool(raw.get("prevented", False)))


@dataclass(frozen=True, slots=True)
class PageInfo:
    """One registered page."""

    path: str
    module: str
    title: str | None
