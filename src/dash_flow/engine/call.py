"""Single-callback resolution: build a Dash request body and diff its response."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from dash_flow.errors import CallbackNotRunnableError
from dash_flow.parse import (
    JsonObj,
    JsonValue,
    MatchValues,
    PropChange,
    WildcardKind,
    canonical_id,
    find_matching_ids,
    has_wildcard,
    wire_id,
)
from dash_flow.types import (
    Callback,
    CallbackRequest,
    CallbackResponse,
    OutputRef,
    PropRef,
    WireInput,
    WireOutput,
)


@dataclass(frozen=True, slots=True)
class OutputChange:
    """One output prop after a callback ran."""

    output: str
    id: str
    prop: str
    changed: bool
    after: JsonValue = None
    before: JsonValue = None

    def to_json(self) -> JsonObj:
        out: JsonObj = {
            "output": self.output,
            "id": self.id,
            "prop": self.prop,
            "changed": self.changed,
            "after": self.after,
        }
        if isinstance(self.before, (str, int, float, bool)):
            out["before"] = self.before
        return out


@dataclass(frozen=True, slots=True)
class LookupContext:
    """Component props, overrides, and changed triggers used to build a callback request."""

    page_props: Mapping[str, JsonObj]
    overrides_by_key: Mapping[str, PropChange] = field(default_factory=dict)
    changed_props: frozenset[tuple[str, str]] = frozenset()
    changed_override: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class CallbackCall:
    """Resolved Dash callback request paired with its concrete output refs."""

    callback: Callback
    flat_outputs: tuple[OutputRef, ...]
    request: CallbackRequest

    @staticmethod
    def build(
        callback: Callback,
        match_values: MatchValues,
        ctx: LookupContext,
    ) -> CallbackCall | None:
        mounted_ids = tuple(ctx.page_props.keys())
        binding_map = dict(match_values)
        resolved_outputs = resolve_outputs(callback.outputs, mounted_ids, binding_map)
        if resolved_outputs is None:
            return None
        outputs, flat_outputs = resolved_outputs
        if not flat_outputs:
            return None
        inputs = resolve_refs(callback.inputs, mounted_ids, binding_map, ctx)
        state = resolve_refs(callback.state, mounted_ids, binding_map, ctx)
        if inputs is None or state is None:
            return None
        changed = resolve_changed_prop_ids(inputs, ctx)
        return CallbackCall(
            callback=callback,
            flat_outputs=flat_outputs,
            request=CallbackRequest(
                output=callback.output,
                outputs=outputs,
                inputs=inputs,
                state=state,
                changed_prop_ids=changed,
            ),
        )

    def diff_response(
        self, response: CallbackResponse, page_props: Mapping[str, JsonObj]
    ) -> tuple[OutputChange, ...]:
        if response.prevented:
            return ()
        changes: list[OutputChange] = []
        for out in self.flat_outputs:
            entry = response.outputs.get(out.id)
            if not isinstance(entry, dict) or out.prop not in entry:
                continue
            after = entry[out.prop]
            before = read_prop(out.id, out.prop, page_props)
            changes.append(
                OutputChange(
                    output=self.callback.output,
                    id=out.id,
                    prop=out.prop,
                    changed=before != after,
                    after=after,
                    before=before,
                )
            )
        return tuple(changes)


def resolve_outputs(
    output_refs: tuple[OutputRef, ...],
    mounted_ids: Sequence[str],
    binding: Mapping[str, JsonValue],
) -> tuple[tuple[WireOutput, ...], tuple[OutputRef, ...]] | None:
    """Resolve wildcard or concrete `OutputRef`s against mounted component IDs."""
    wire_items: list[WireOutput] = []
    flat_items: list[OutputRef] = []
    for out in output_refs:
        if has_wildcard(out.id, (WildcardKind.ALL, WildcardKind.ALLSMALLER)):
            matched = tuple(
                OutputRef(id=cid, prop=out.prop)
                for cid in find_matching_ids(out.id, mounted_ids, binding)
            )
            wire_items.append(matched)
            flat_items.extend(matched)
        elif has_wildcard(out.id, (WildcardKind.MATCH,)):
            matched_ids = find_matching_ids(out.id, mounted_ids, binding)
            if not matched_ids:
                return None
            ref = OutputRef(id=matched_ids[0], prop=out.prop)
            wire_items.append(ref)
            flat_items.append(ref)
        else:
            ref = OutputRef(id=canonical_id(out.id), prop=out.prop)
            wire_items.append(ref)
            flat_items.append(ref)
    return tuple(wire_items), tuple(flat_items)


def resolve_refs(
    refs: Iterable[PropRef],
    mounted_ids: Sequence[str],
    binding: Mapping[str, JsonValue],
    ctx: LookupContext,
) -> tuple[WireInput, ...] | None:
    """Resolve input or state `PropRef`s with current `page_props` values."""
    resolved: list[WireInput] = []
    for ref in refs:
        if has_wildcard(ref.id, (WildcardKind.ALL, WildcardKind.ALLSMALLER)):
            matched = find_matching_ids(ref.id, mounted_ids, binding)
            resolved.append(tuple(_concrete_prop_ref(cid, ref.prop, ctx) for cid in matched))
        elif has_wildcard(ref.id, (WildcardKind.MATCH,)):
            matched = find_matching_ids(ref.id, mounted_ids, binding)
            if not matched:
                return None
            resolved.append(_concrete_prop_ref(matched[0], ref.prop, ctx))
        else:
            resolved.append(_concrete_prop_ref(canonical_id(ref.id), ref.prop, ctx))
    return tuple(resolved)


def _concrete_prop_ref(component_id: str, prop: str, ctx: LookupContext) -> PropRef:
    key = f"{component_id}.{prop}"
    override = ctx.overrides_by_key.get(key)
    value = (
        override.value if override is not None else read_prop(component_id, prop, ctx.page_props)
    )
    if prop == "children" and override is None and value is not None:
        value = sync_children_tree(value, ctx.page_props)
    return PropRef(id=component_id, prop=prop, value=value)


def resolve_changed_prop_ids(inputs: tuple[WireInput, ...], ctx: LookupContext) -> tuple[str, ...]:
    """Compute Dash `changedPropIds` for a callback request."""
    if ctx.changed_override is not None:
        return ctx.changed_override
    if ctx.changed_props:
        matched: list[str] = []
        for item in inputs:
            refs = (item,) if isinstance(item, PropRef) else item
            for ref in refs:
                cid = canonical_id(ref.id)
                if (cid, ref.prop) in ctx.changed_props:
                    matched.append(f"{cid}.{ref.prop}")
        return tuple(matched)
    if ctx.overrides_by_key:
        return tuple(ctx.overrides_by_key)
    for item in inputs:
        if isinstance(item, PropRef):
            return (item.key,)
        if item:
            return (item[0].key,)
    return ()


def read_prop(component_id: str, prop: str, page_props: Mapping[str, JsonObj]) -> JsonValue:
    """Read a prop from `page_props`, supplying Dash defaults for `id` and `n_clicks`."""
    if prop == "id":
        return wire_id(component_id)
    props = page_props.get(component_id)
    value = props.get(prop) if isinstance(props, dict) else None
    if value is None and prop == "n_clicks":
        return 0
    return value


def sync_children_tree(value: JsonValue, page_props: Mapping[str, JsonObj]) -> JsonValue:
    """Keep `State(..., 'children')` consistent with in-memory `page_props`."""
    if isinstance(value, list):
        return [sync_children_tree(item, page_props) for item in value]
    if not isinstance(value, dict) or "type" not in value or "props" not in value:
        return value
    raw_props = value["props"]
    if not isinstance(raw_props, dict):
        return value
    props = dict(raw_props)
    raw_id = props.get("id")
    if isinstance(raw_id, (str, Mapping)):
        live = page_props.get(canonical_id(raw_id))
        if live is not None:
            for key, val in live.items():
                if key != "children" or not isinstance(props.get("children"), (list, dict)):
                    props[key] = val
    if "children" in props:
        props["children"] = sync_children_tree(props["children"], page_props)
    return {**value, "props": props}


def split_runnable_callbacks[T](
    items: Iterable[T], get_callback: Callable[[T], Callback]
) -> tuple[list[T], tuple[str, ...]]:
    """Split items into runnable ones and clientside callbacks skipped by dash-flow."""
    runnable: list[T] = []
    skipped: list[str] = []
    for item in items:
        callback = get_callback(item)
        if callback.clientside:
            skipped.append(f"{callback.output}: clientside")
        else:
            runnable.append(item)
    return runnable, tuple(skipped)


def ensure_runnable(callback: Callback) -> None:
    """Raise `CallbackNotRunnableError` when `callback` is clientside."""
    if callback.clientside:
        raise CallbackNotRunnableError(f"cannot run clientside callback {callback.output!r}")
