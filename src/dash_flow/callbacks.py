"""Turn the dependencies list into a simple callback graph.

For each callback you get what goes in, what comes out, which values each
input can take (from its `options`/`values` prop), and flags for anything
`dash-flow` cannot run (clientside).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from itertools import chain
from operator import attrgetter

from dash_flow.errors import OptionsNotFoundError
from dash_flow.layout import component_props, options_for
from dash_flow.load import AppSession
from dash_flow.models import CallbackSpec, JsonObj, PropRef
from dash_flow.pattern import canonical_id, has_wildcard


@dataclass(frozen=True, slots=True)
class CallbackSummary:
    """One callback as the agent sees it."""

    output: str
    inputs: tuple[PropRef, ...] = ()
    state: tuple[PropRef, ...] = ()
    input_values: JsonObj = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    clientside: bool = False

    @staticmethod
    def from_spec(dep: CallbackSpec, props_by_id: Mapping[str, JsonObj]) -> CallbackSummary:
        """Build a summary from a parsed Dash callback spec and component props."""
        notes = ("clientside: cannot be run by dash-flow",) if dep.clientside else ()
        return CallbackSummary(
            output=dep.output,
            inputs=tuple(dep.inputs),
            state=tuple(dep.state),
            input_values=_input_values(chain(dep.inputs, dep.state), props_by_id),
            notes=notes,
            clientside=dep.clientside,
        )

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
    return sorted(
        (CallbackSummary.from_spec(dep, props_by_id) for dep in deps),
        key=attrgetter("output"),
    )


def _input_values(refs: Iterable[PropRef], props_by_id: Mapping[str, JsonObj]) -> JsonObj:
    """{"id.prop": [allowed values]} from options/values props."""
    values: JsonObj = {}
    for ref in refs:
        if has_wildcard(ref.id):
            continue
        cid = canonical_id(ref.id)
        try:
            options = options_for(cid, ref.prop, props_by_id)
        except OptionsNotFoundError:
            continue
        values[ref.key] = options
    return values
