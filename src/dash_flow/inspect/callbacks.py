"""Turn the registered callback list into a sorted summary graph."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from itertools import chain
from operator import attrgetter

from dash_flow.client import AppClient, extract_app_props
from dash_flow.errors import OptionsNotFoundError
from dash_flow.layout import options_for
from dash_flow.parse import JsonObj, canonical_id, has_wildcard
from dash_flow.types import Callback, PropRef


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
    def from_callback(callback: Callback, page_props: Mapping[str, JsonObj]) -> CallbackSummary:
        """Build a summary from a parsed `Callback` and component `page_props`."""
        notes = ("clientside: cannot be run by dash-flow",) if callback.clientside else ()
        return CallbackSummary(
            output=callback.output,
            inputs=callback.inputs,
            state=callback.state,
            input_values=_input_values(chain(callback.inputs, callback.state), page_props),
            notes=notes,
            clientside=callback.clientside,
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


def callback_map(client: AppClient) -> tuple[CallbackSummary, ...]:
    """Return all callbacks sorted by output name."""
    callbacks = client.callbacks()
    page_props = extract_app_props(client)
    return tuple(
        sorted(
            (CallbackSummary.from_callback(cb, page_props) for cb in callbacks),
            key=attrgetter("output"),
        )
    )


def _input_values(refs: Iterable[PropRef], page_props: Mapping[str, JsonObj]) -> JsonObj:
    """`{"id.prop": [allowed values]}` from `options`/`values` props."""
    values: JsonObj = {}
    for ref in refs:
        if has_wildcard(ref.id):
            continue
        cid = canonical_id(ref.id)
        try:
            options = options_for(cid, ref.prop, page_props)
        except OptionsNotFoundError:
            continue
        values[ref.key] = options
    return values
