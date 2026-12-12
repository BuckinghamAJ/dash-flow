"""Public callback execution entry points: `invoke`, `apply_change`, `run_initial`, `explore`."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from dash_flow.client import AppClient, extract_app_props
from dash_flow.engine.call import (
    CallbackCall,
    LookupContext,
    OutputChange,
    ensure_runnable,
    read_prop,
    split_runnable_callbacks,
)
from dash_flow.engine.cascade import (
    MountDiff,
    is_state,
    is_trigger,
    output_mounted,
    propagate,
    run_call,
    triggered_callbacks,
)
from dash_flow.errors import CallbackNotFoundError
from dash_flow.layout import options_for
from dash_flow.parse import (
    ComponentIdLike,
    JsonObj,
    JsonValue,
    MatchValues,
    PropChange,
    WildcardKind,
    canonical_id,
    enumerate_match_values,
    extract_match_values,
    find_matching_ids,
    has_wildcard,
    match_values_for_trigger,
    parse_prop_assignments,
    split_id_prop,
)
from dash_flow.types import Callback, CallbackResponse, PropRef


@dataclass(frozen=True, slots=True)
class SetResult:
    """What `dash-flow set` reports: the change and everything it affected."""

    key: str
    from_value: JsonValue = None
    to_value: JsonValue = None
    outputs: tuple[OutputChange, ...] = ()
    skipped_client_callbacks: tuple[str, ...] = ()

    def to_json(self) -> JsonObj:
        return {
            "changed": {self.key: {"from": self.from_value, "to": self.to_value}},
            "outputs": [change.to_json() for change in self.outputs],
            "skipped_client_callbacks": list(self.skipped_client_callbacks),
        }


@dataclass(frozen=True, slots=True)
class ExploreResult:
    """One option tried by `dash-flow explore`, with everything it produced."""

    key: str
    value: JsonValue = None
    outputs: JsonObj = field(default_factory=dict)
    skipped_client_callbacks: tuple[str, ...] = ()

    def to_json(self) -> JsonObj:
        return {
            "set": {self.key: self.value},
            "outputs": self.outputs,
            "skipped_client_callbacks": list(self.skipped_client_callbacks),
        }


def invoke(
    client: AppClient,
    output: str,
    changes: tuple[PropChange, ...] = (),
    *,
    page_props: Mapping[str, JsonObj] | None = None,
    changed_prop_ids: tuple[str, ...] | None = None,
) -> CallbackResponse:
    """Run the callback whose output id matches `output`, returning its raw response."""
    callback = client.find_callback(output)
    current = extract_app_props(client) if page_props is None else page_props
    match_values = _match_values_for_direct_invoke(callback, changes, tuple(current.keys()))
    ctx = LookupContext(
        page_props=current,
        overrides_by_key={change.key: change for change in changes},
        changed_override=changed_prop_ids,
    )
    return _invoke_callback(client, callback, ctx, match_values=match_values)


def _match_values_for_direct_invoke(
    callback: Callback,
    changes: tuple[PropChange, ...],
    mounted_ids: Sequence[str],
) -> MatchValues:
    match_templates = callback.match_templates()
    if not match_templates:
        return ()
    if changes:
        candidates = _collect_change_bindings(callback, match_templates, changes, mounted_ids)
        if len(candidates) > 1:
            raise CallbackNotFoundError(
                f"ambiguous settings for pattern-matching callback {callback.output!r}; "
                "target a single concrete instance"
            )
        if len(candidates) == 1:
            return candidates[0]
    all_bindings = enumerate_match_values(match_templates, mounted_ids)
    if len(all_bindings) == 1:
        return all_bindings[0]
    raise CallbackNotFoundError(
        f"pattern-matching callback {callback.output!r} requires settings targeting "
        "a single concrete instance"
    )


def _collect_change_bindings(
    callback: Callback,
    match_templates: tuple[ComponentIdLike, ...],
    changes: tuple[PropChange, ...],
    mounted_ids: Sequence[str],
) -> list[MatchValues]:
    direct = _bindings_from_changes(match_templates, changes)
    if direct:
        return direct
    template_inputs = callback.template_inputs()
    seen: list[MatchValues] = []
    for change in changes:
        for binding in match_values_for_trigger(
            template_inputs, match_templates, (change.id, change.prop), mounted_ids
        ):
            if binding not in seen:
                seen.append(binding)
    return seen


def _bindings_from_changes(
    match_templates: tuple[ComponentIdLike, ...], changes: tuple[PropChange, ...]
) -> list[MatchValues]:
    seen: list[MatchValues] = []
    for change in changes:
        for tpl in match_templates:
            binding = extract_match_values(tpl, change.id)
            if binding is not None and binding not in seen:
                seen.append(binding)
    return seen


def _invoke_callback(
    client: AppClient,
    callback: Callback,
    ctx: LookupContext,
    *,
    match_values: MatchValues = (),
) -> CallbackResponse:
    ensure_runnable(callback)
    call = CallbackCall.build(callback, match_values, ctx)
    if call is None:
        raise CallbackNotFoundError(f"matching components are not mounted for {callback.output!r}")
    return client.call_callback(call.request)


def apply_change(
    client: AppClient,
    change: PropChange | str,
    *,
    path: str | None = None,
    page_props: Mapping[str, JsonObj] | None = None,
    max_cascade_steps: int | None = None,
) -> SetResult:
    """Apply a `PropChange` (or `'id.prop=value'`), run triggered cascades, report changes."""
    if isinstance(change, str):
        (prop_change,) = parse_prop_assignments((change,))
    else:
        prop_change = change

    callbacks = client.callbacks()
    fires_trigger = is_trigger(callbacks, prop_change.id, prop_change.prop)
    if not fires_trigger and not is_state(callbacks, prop_change.id, prop_change.prop):
        raise CallbackNotFoundError(f"no callback is triggered by {prop_change.key}")

    working = extract_app_props(client, path=path) if page_props is None else dict(page_props)
    from_value = read_prop(prop_change.id, prop_change.prop, working)
    working[prop_change.id] = {
        **working.get(prop_change.id, {}),
        prop_change.prop: prop_change.value,
    }

    if not fires_trigger:
        return SetResult(
            key=prop_change.key,
            from_value=from_value,
            to_value=prop_change.value,
            outputs=(),
            skipped_client_callbacks=(),
        )

    changes, skipped = propagate(
        client,
        working,
        ((prop_change.id, prop_change.prop),),
        max_cascade_steps=max_cascade_steps,
    )
    return SetResult(
        key=prop_change.key,
        from_value=from_value,
        to_value=prop_change.value,
        outputs=changes,
        skipped_client_callbacks=skipped,
    )


def run_initial(
    client: AppClient,
    *,
    path: str = "/",
    page_props: Mapping[str, JsonObj] | None = None,
    max_cascade_steps: int | None = None,
) -> tuple[tuple[OutputChange, ...], tuple[str, ...]]:
    """Run all `prevent_initial_call=False` callbacks for the active page and cascade."""
    callbacks = client.callbacks()
    working = extract_app_props(client, path=path) if page_props is None else dict(page_props)
    mounted_ids = tuple(working.keys())
    initial_callbacks = [cb for cb in callbacks if _is_initial_for_page(cb, mounted_ids)]
    runnable, skipped = split_runnable_callbacks(initial_callbacks, lambda cb: cb)

    changes: list[OutputChange] = []
    cascade_triggers: list[tuple[str, str]] = []
    mount_diffs: list[MountDiff] = []
    for call in _iter_initial_calls(runnable, mounted_ids, working):
        callback_changes, diff = run_call(client, call, working)
        changes.extend(callback_changes)
        cascade_triggers.extend((c.id, c.prop) for c in callback_changes)
        if diff.added or diff.removed:
            mount_diffs.append(diff)

    if not cascade_triggers and not mount_diffs:
        return tuple(changes), skipped

    more_changes, more_skipped = propagate(
        client,
        working,
        tuple(cascade_triggers),
        initial_mount_diffs=tuple(mount_diffs),
        max_cascade_steps=max_cascade_steps,
    )
    changes.extend(more_changes)
    return tuple(changes), tuple(dict.fromkeys((*skipped, *more_skipped)))


def _iter_initial_calls(
    runnable: list[Callback],
    mounted_ids: Sequence[str],
    page_props: Mapping[str, JsonObj],
) -> Iterable[CallbackCall]:
    ctx = LookupContext(page_props=page_props, changed_override=())
    for callback in runnable:
        bindings = (
            enumerate_match_values(callback.match_templates(), mounted_ids)
            if callback.pattern_matching
            else ((),)
        )
        for binding in bindings:
            call = CallbackCall.build(callback, binding, ctx)
            if call is not None:
                yield call


def _is_initial_for_page(callback: Callback, mounted_ids: Sequence[str]) -> bool:
    if callback.prevent_initial_call or "_pages_content" in callback.output or not callback.inputs:
        return False
    mounted_set = set(mounted_ids)
    non_multi_outputs = [
        out
        for out in callback.outputs
        if not has_wildcard(out.id, (WildcardKind.ALL, WildcardKind.ALLSMALLER))
    ]
    if not all(output_mounted(out, mounted_ids, mounted_set) for out in non_multi_outputs):
        return False
    if not any(output_mounted(out, mounted_ids, mounted_set) for out in callback.outputs):
        return False
    return all(_input_mounted_for_initial(ref, mounted_ids, mounted_set) for ref in callback.inputs)


def _input_mounted_for_initial(
    ref: PropRef, mounted_ids: Sequence[str], mounted_set: set[str]
) -> bool:
    cid = canonical_id(ref.id)
    if cid.startswith("_pages_"):
        return False
    if has_wildcard(ref.id, (WildcardKind.ALL, WildcardKind.ALLSMALLER)):
        return True
    if has_wildcard(ref.id, (WildcardKind.MATCH,)):
        return bool(find_matching_ids(ref.id, mounted_ids))
    return cid in mounted_set


@dataclass(frozen=True, slots=True)
class _ExploreCriteria:
    id_: str
    prop: str
    runnable: tuple[Callback, ...]
    skipped: tuple[str, ...]
    page_props: Mapping[str, JsonObj]


def explore(client: AppClient, prop_path: str) -> list[ExploreResult]:
    """Try every option of one input (`id.prop`) and collect the outputs."""
    component_id, prop = split_id_prop(prop_path)
    page_props = extract_app_props(client)
    options = options_for(component_id, prop, page_props)
    deps = triggered_callbacks(client.callbacks(), component_id, prop)
    if not deps:
        raise CallbackNotFoundError(f"no callback is triggered by {component_id}.{prop}")
    runnable, skipped = split_runnable_callbacks(deps, lambda cb: cb)
    criteria = _ExploreCriteria(
        id_=component_id,
        prop=prop,
        runnable=tuple(runnable),
        skipped=skipped,
        page_props=page_props,
    )
    return [_explore_option(client, criteria, option) for option in options]


def _explore_option(
    client: AppClient, criteria: _ExploreCriteria, option: JsonValue
) -> ExploreResult:
    change = PropChange(id=criteria.id_, prop=criteria.prop, value=option)
    mounted_ids = tuple(criteria.page_props.keys())
    outputs: JsonObj = {}
    for callback in criteria.runnable:
        bindings = match_values_for_trigger(
            callback.template_inputs(),
            callback.match_templates(),
            (criteria.id_, criteria.prop),
            mounted_ids,
        )
        ctx = LookupContext(
            page_props=criteria.page_props,
            overrides_by_key={change.key: change},
            changed_override=(change.key,),
        )
        merged: JsonObj = {}
        for binding in bindings:
            resp = _invoke_callback(client, callback, ctx, match_values=binding)
            merged.update(resp.outputs)
        outputs[callback.output] = merged
    return ExploreResult(
        key=change.key,
        value=option,
        outputs=outputs,
        skipped_client_callbacks=criteria.skipped,
    )
