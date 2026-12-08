"""Turn the dependencies list into a simple callback graph.

For each callback you get what goes in, what comes out, which values each
input can take (from its `options`/`values` prop), and flags for anything
`dij` cannot run (clientside, pattern matching).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from itertools import chain

from dash_interaction_json.errors import OptionsNotFoundError
from dash_interaction_json.layout import component_props, options_for
from dash_interaction_json.load import AppSession
from dash_interaction_json.models import CallbackSpec, JsonObj, PropRef


@dataclass(frozen=True, slots=True)
class CallbackSummary:
    """One callback as the agent sees it."""

    output: str
    inputs: tuple[PropRef, ...] = ()
    state: tuple[PropRef, ...] = ()
    input_values: JsonObj = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    clientside: bool = False

    def to_json(self) -> JsonObj:
        out: JsonObj = {
            "output": self.output,
            "inputs": [_ref_json(ref) for ref in self.inputs],
            "state": [_ref_json(ref) for ref in self.state],
        }
        if self.input_values:
            out["input_values"] = self.input_values
        if self.notes:
            out["notes"] = list(self.notes)
        out["clientside"] = self.clientside
        return out


def _ref_json(ref: PropRef) -> JsonObj:
    return {"id": ref.id, "prop": ref.prop}


def callback_map(session: AppSession) -> list[CallbackSummary]:
    deps = session.dependencies()
    props_by_id = component_props(session)
    return [_summary(dep, props_by_id) for dep in deps]


def _summary(dep: CallbackSpec, props_by_id: Mapping[str, JsonObj]) -> CallbackSummary:
    values = _input_values(chain(dep.inputs, dep.state), props_by_id)
    notes = []
    if dep.clientside:
        notes.append("clientside: cannot be run by dij")
    if dep.pattern_matching:
        notes.append("pattern matching: cannot be run by dij")
    return CallbackSummary(
        output=dep.output,
        inputs=tuple(dep.inputs),
        state=tuple(dep.state),
        input_values=values,
        notes=tuple(notes),
        clientside=dep.clientside,
    )


def _input_values(refs: Iterable[PropRef], props_by_id: Mapping[str, JsonObj]) -> JsonObj:
    """{"id.prop": [allowed values]} from options/values props."""
    values: JsonObj = {}
    for ref in refs:
        if not isinstance(ref.id, str):
            continue
        try:
            options = options_for(ref.id, ref.prop, props_by_id)
        except OptionsNotFoundError:
            continue
        values[ref.key] = options
    return values
