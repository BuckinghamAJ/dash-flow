"""Run callbacks headlessly and report their output.

Builds the `/_dash-update-component` request body correctly (single, multi-output,
or pattern-matching `MATCH`/`ALL`/`ALLSMALLER`), fills input values from the
app's current layout unless overridden, and propagates cascades and mounts.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import chain

from dash_flow.config import Config
from dash_flow.errors import (
    CallbackCycleError,
    CallbackNotFoundError,
    CallbackNotRunnableError,
)
from dash_flow.layout import component_props, options_for, props_from_tree
from dash_flow.load import AppSession
from dash_flow.models import (
    CallbackBody,
    CallbackResponse,
    CallbackSpec,
    JsonObj,
    JsonValue,
    OutputRef,
    PropRef,
    WireInput,
    WireOutput,
    parse_tree,
)
from dash_flow.pattern import (
    WILDCARD_MATCH_ONLY,
    WILDCARD_MULTI,
    ComponentIdLike,
    ConcreteBinding,
    bindings_for_trigger,
    canonical_id,
    enumerate_match_bindings,
    extract_match_binding,
    has_wildcard,
    match_mounted,
    matches_trigger_template,
    split_id_prop,
    split_set_spec,
    wire_id,
)

MAX_CASCADE_STEPS = 50


@dataclass(frozen=True, slots=True)
class InputSetting:
    """One input override: id.prop = value."""

    id: str
    prop: str
    value: JsonValue

    @property
    def key(self) -> str:
        return f"{self.id}.{self.prop}"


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
        if _scalar(self.before):
            out["before"] = self.before
        return out


@dataclass(frozen=True, slots=True)
class SetResult:
    """What `dash-flow set` reports: the change and everything it affected."""

    key: str
    from_value: JsonValue = None
    to_value: JsonValue = None
    outputs: tuple[OutputChange, ...] = ()
    not_run: tuple[str, ...] = ()

    def to_json(self) -> JsonObj:
        return {
            "changed": {self.key: {"from": self.from_value, "to": self.to_value}},
            "outputs": [change.to_json() for change in self.outputs],
            "not_run": list(self.not_run),
        }


@dataclass(frozen=True, slots=True)
class ExploreResult:
    """One option tried by `dash-flow explore`, with everything it produced."""

    key: str
    value: JsonValue = None
    outputs: JsonObj = field(default_factory=dict)
    not_run: tuple[str, ...] = ()

    def to_json(self) -> JsonObj:
        return {
            "set": {self.key: self.value},
            "outputs": self.outputs,
            "not_run": list(self.not_run),
        }


@dataclass(frozen=True, slots=True)
class _LookupContext:
    """Component props, overrides, and trigger frontier used to build a callback body."""

    working: Mapping[str, JsonObj]
    settings_by_key: Mapping[str, InputSetting] = field(default_factory=dict)
    frontier_set: frozenset[tuple[str, str]] = frozenset()
    changed_override: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class _CallbackCall:
    """Resolved Dash callback request body paired with its concrete output refs."""

    dep: CallbackSpec
    flat_outputs: tuple[OutputRef, ...]
    body: CallbackBody


@dataclass(frozen=True, slots=True)
class _MountedChildrenChange:
    """Component IDs added or removed when a `children` prop changes."""

    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _ScheduledCallback:
    """One callback and `MATCH` binding queued to run in a cascade wave."""

    dep_idx: int
    dep: CallbackSpec
    binding: ConcreteBinding
    changed_override: tuple[str, ...] | None = None


def _normalize_settings(settings: tuple[InputSetting, ...]) -> tuple[InputSetting, ...]:
    return tuple(InputSetting(id=canonical_id(s.id), prop=s.prop, value=s.value) for s in settings)


def _template_inputs(dep: CallbackSpec) -> tuple[tuple[ComponentIdLike, str], ...]:
    return tuple((ref.id, ref.prop) for ref in dep.inputs)


def _match_templates(dep: CallbackSpec) -> tuple[ComponentIdLike, ...]:
    return tuple(
        item_id
        for item_id in chain(
            (out.id for out in dep.output_refs),
            (ref.id for ref in dep.inputs),
            (ref.id for ref in dep.state),
        )
        if has_wildcard(item_id, WILDCARD_MATCH_ONLY)
    )


def invoke(
    session: AppSession,
    output: str,
    settings: tuple[InputSetting, ...] = (),
    *,
    props: Mapping[str, JsonObj] | None = None,
    changed_prop_ids: tuple[str, ...] | None = None,
) -> CallbackResponse:
    """Run the callback whose output id contains `output`, return its response.

    Inputs not named in `settings` use the values currently in the app's layout.
    """
    dep = session.find_callback(output)
    normalized = _normalize_settings(settings)
    current = component_props(session) if props is None else props
    binding = _binding_for_direct_invoke(dep, normalized, tuple(current.keys()))
    ctx = _LookupContext(
        working=current,
        settings_by_key={setting.key: setting for setting in normalized},
        changed_override=changed_prop_ids,
    )
    return _invoke_dep(session, dep, ctx, binding=binding)


def _binding_for_direct_invoke(
    dep: CallbackSpec,
    settings: tuple[InputSetting, ...],
    mounted_ids: Sequence[str],
) -> ConcreteBinding:
    match_templates = _match_templates(dep)
    if not match_templates:
        return ()
    if settings:
        candidates = _collect_setting_bindings(dep, match_templates, settings, mounted_ids)
        if len(candidates) > 1:
            raise CallbackNotFoundError(
                f"ambiguous settings for pattern-matching callback {dep.output!r}; "
                "target a single concrete instance"
            )
        if len(candidates) == 1:
            return candidates[0]
    all_bindings = enumerate_match_bindings(match_templates, mounted_ids)
    if len(all_bindings) == 1:
        return all_bindings[0]
    raise CallbackNotFoundError(
        f"pattern-matching callback {dep.output!r} requires settings targeting "
        "a single concrete instance"
    )


def _collect_setting_bindings(
    dep: CallbackSpec,
    match_templates: tuple[ComponentIdLike, ...],
    settings: tuple[InputSetting, ...],
    mounted_ids: Sequence[str],
) -> list[ConcreteBinding]:
    direct = _bindings_from_settings(match_templates, settings)
    if direct:
        return direct
    template_inputs = _template_inputs(dep)
    seen: list[ConcreteBinding] = []
    for setting in settings:
        for binding in bindings_for_trigger(
            template_inputs, match_templates, (setting.id, setting.prop), mounted_ids
        ):
            if binding not in seen:
                seen.append(binding)
    return seen


def _bindings_from_settings(
    match_templates: tuple[ComponentIdLike, ...], settings: tuple[InputSetting, ...]
) -> list[ConcreteBinding]:
    seen: list[ConcreteBinding] = []
    for setting in settings:
        for tpl in match_templates:
            binding = extract_match_binding(tpl, setting.id)
            if binding is not None and binding not in seen:
                seen.append(binding)
    return seen


def _invoke_dep(
    session: AppSession,
    dep: CallbackSpec,
    ctx: _LookupContext,
    *,
    binding: ConcreteBinding = (),
) -> CallbackResponse:
    _check_runnable(dep)
    call = _build_callback_call(dep, binding, ctx)
    if call is None:
        raise CallbackNotFoundError(f"matching components are not mounted for {dep.output!r}")
    return session.call_callback(call.body)


def apply_setting(
    session: AppSession,
    setting: InputSetting,
    *,
    path: str | None = None,
    props: Mapping[str, JsonObj] | None = None,
) -> SetResult:
    """Apply a typed InputSetting, run triggered callbacks and cascades, report changes."""
    cid = canonical_id(setting.id)
    normalized = InputSetting(id=cid, prop=setting.prop, value=setting.value)
    deps = session.dependencies_tuple()
    is_trigger = any(
        ref.prop == normalized.prop and matches_trigger_template(ref.id, cid)
        for dep in deps
        for ref in dep.inputs
    )
    if not is_trigger and not _is_callback_state(deps, cid, normalized.prop):
        raise CallbackNotFoundError(f"no callback is triggered by {normalized.key}")

    working = component_props(session, path=path) if props is None else dict(props)
    from_value = _old_value(cid, normalized.prop, working)
    working[cid] = {**working.get(cid, {}), normalized.prop: normalized.value}

    if not is_trigger:
        return SetResult(
            key=normalized.key,
            from_value=from_value,
            to_value=normalized.value,
            outputs=(),
            not_run=(),
        )

    changes, blocked = _propagate(session, deps, working, ((cid, normalized.prop),))

    return SetResult(
        key=normalized.key,
        from_value=from_value,
        to_value=normalized.value,
        outputs=changes,
        not_run=blocked,
    )


def apply_set(session: AppSession, spec: str, *, path: str | None = None) -> SetResult:
    """Change one input and show exactly what changed.

    `spec` is "id.prop=value". Runs every callback the change triggers (plus any
    downstream cascades) and reports what changed.
    """
    (setting,) = parse_set_specs([spec])
    return apply_setting(session, setting, path=path)


def run_initial_callbacks(
    session: AppSession,
    *,
    path: str = "/",
    props: Mapping[str, JsonObj] | None = None,
) -> tuple[tuple[OutputChange, ...], tuple[str, ...]]:
    """Run all `prevent_initial_call=False` callbacks for the active page and cascade."""
    deps = session.dependencies_tuple()
    working = component_props(session, path=path) if props is None else dict(props)
    mounted_ids = tuple(working.keys())
    initial_deps = [dep for dep in deps if _is_initial_for_page(dep, mounted_ids)]
    runnable, blocked = runnable_callbacks(initial_deps)

    changes: list[OutputChange] = []
    cascade_triggers: list[tuple[str, str]] = []
    mount_changes: list[_MountedChildrenChange] = []
    for call in _iter_initial_calls(runnable, mounted_ids, working):
        dep_changes, delta = _run_call(session, call, working)
        changes.extend(dep_changes)
        cascade_triggers.extend((c.id, c.prop) for c in dep_changes)
        if delta.added or delta.removed:
            mount_changes.append(delta)

    if not cascade_triggers and not mount_changes:
        return tuple(changes), blocked

    more_changes, more_blocked = _propagate(
        session,
        deps,
        working,
        tuple(cascade_triggers),
        initial_deltas=tuple(mount_changes),
    )
    changes.extend(more_changes)
    return tuple(changes), _dedupe_str((*blocked, *more_blocked))


def _iter_initial_calls(
    runnable: list[CallbackSpec],
    mounted_ids: Sequence[str],
    working: Mapping[str, JsonObj],
) -> Iterable[_CallbackCall]:
    ctx = _LookupContext(working=working, changed_override=())
    for dep in runnable:
        bindings = (
            enumerate_match_bindings(_match_templates(dep), mounted_ids)
            if dep.pattern_matching
            else ((),)
        )
        for binding in bindings:
            call = _build_callback_call(dep, binding, ctx)
            if call is not None:
                yield call


def _is_initial_for_page(dep: CallbackSpec, mounted_ids: Sequence[str]) -> bool:
    if dep.prevent_initial_call or "_pages_content" in dep.output or not dep.inputs:
        return False
    mounted_set = set(mounted_ids)
    non_multi_outputs = [out for out in dep.output_refs if not has_wildcard(out.id, WILDCARD_MULTI)]
    if not all(_output_mounted(out, mounted_ids, mounted_set) for out in non_multi_outputs):
        return False
    if not any(_output_mounted(out, mounted_ids, mounted_set) for out in dep.output_refs):
        return False
    return all(_input_mounted_for_initial(ref, mounted_ids, mounted_set) for ref in dep.inputs)


def _output_mounted(out: OutputRef, mounted_ids: Sequence[str], mounted_set: set[str]) -> bool:
    if out.id.startswith("_pages_"):
        return True
    if has_wildcard(out.id):
        return bool(match_mounted(out.id, mounted_ids))
    return out.id in mounted_set


def _input_mounted_for_initial(
    ref: PropRef, mounted_ids: Sequence[str], mounted_set: set[str]
) -> bool:
    cid = canonical_id(ref.id)
    if cid.startswith("_pages_"):
        return False
    if has_wildcard(ref.id, WILDCARD_MULTI):
        return True
    if has_wildcard(ref.id, WILDCARD_MATCH_ONLY):
        return bool(match_mounted(ref.id, mounted_ids))
    return cid in mounted_set


def _is_callback_state(deps: tuple[CallbackSpec, ...], id_: str, prop: str) -> bool:
    return any(
        ref.prop == prop and matches_trigger_template(ref.id, id_)
        for dep in deps
        for ref in dep.state
    )


type TriggerIndex = dict[tuple[str, str], tuple[tuple[int, CallbackSpec], ...]]


def _build_trigger_index(
    deps: tuple[CallbackSpec, ...],
) -> tuple[TriggerIndex, tuple[tuple[int, CallbackSpec], ...]]:
    buckets: dict[tuple[str, str], list[tuple[int, CallbackSpec]]] = {}
    wildcard_deps: list[tuple[int, CallbackSpec]] = []
    for idx, dep in enumerate(deps):
        if dep.pattern_matching or any(canonical_id(r.id) != r.id for r in dep.inputs):
            wildcard_deps.append((idx, dep))
            continue
        seen_keys: set[tuple[str, str]] = set()
        for ref in dep.inputs:
            key = (canonical_id(ref.id), ref.prop)
            if key not in seen_keys:
                seen_keys.add(key)
                buckets.setdefault(key, []).append((idx, dep))
    return {key: tuple(entries) for key, entries in buckets.items()}, tuple(wildcard_deps)


def _collect_pending_calls(
    index: TriggerIndex,
    wildcard_deps: tuple[tuple[int, CallbackSpec], ...],
    frontier: tuple[tuple[str, str], ...],
    mounted_ids: Sequence[str],
) -> list[_ScheduledCallback]:
    ordered: dict[tuple[int, ConcreteBinding], _ScheduledCallback] = {}
    for trigger in frontier:
        for idx, dep in index.get(trigger, ()):
            ordered.setdefault((idx, ()), _ScheduledCallback(idx, dep, ()))
        for idx, dep in wildcard_deps:
            template_inputs = _template_inputs(dep)
            bindings = bindings_for_trigger(
                template_inputs, _match_templates(dep), trigger, mounted_ids
            )
            for binding in bindings:
                ordered.setdefault((idx, binding), _ScheduledCallback(idx, dep, binding))
    return [ordered[key] for key in sorted(ordered, key=lambda item: item[0])]


def _collect_mount_calls(
    deps: tuple[CallbackSpec, ...],
    deltas: tuple[_MountedChildrenChange, ...],
    mounted_ids: Sequence[str],
) -> list[_ScheduledCallback]:
    added = tuple(dict.fromkeys(cid for delta in deltas for cid in delta.added))
    removed = tuple(dict.fromkeys(cid for delta in deltas for cid in delta.removed))
    if not added and not removed:
        return []

    ordered: dict[tuple[int, ConcreteBinding], _ScheduledCallback] = {}
    for idx, dep in enumerate(deps):
        if "_pages_content" in dep.output:
            continue
        for call in _on_mount_calls(idx, dep, added, mounted_ids):
            ordered.setdefault((idx, call.binding), call)
        for call in _on_multi_membership_calls(idx, dep, (*added, *removed), mounted_ids):
            ordered.setdefault((idx, call.binding), call)
    return list(ordered.values())


def _on_mount_calls(
    idx: int,
    dep: CallbackSpec,
    added: tuple[str, ...],
    mounted_ids: Sequence[str],
) -> Iterable[_ScheduledCallback]:
    if not added or dep.prevent_initial_call:
        return
    template_inputs = _template_inputs(dep)
    match_templates = _match_templates(dep)
    for cid in added:
        if cid.startswith("_pages_"):
            continue
        for ref in dep.inputs:
            if not matches_trigger_template(ref.id, cid):
                continue
            for binding in bindings_for_trigger(
                template_inputs, match_templates, (cid, ref.prop), mounted_ids
            ):
                yield _ScheduledCallback(idx, dep, binding, changed_override=())


def _on_multi_membership_calls(
    idx: int,
    dep: CallbackSpec,
    changed_ids: tuple[str, ...],
    mounted_ids: Sequence[str],
) -> Iterable[_ScheduledCallback]:
    mounted_set = set(mounted_ids)
    if not any(_output_mounted(out, mounted_ids, mounted_set) for out in dep.output_refs):
        return
    match_templates = _match_templates(dep)
    for ref in dep.inputs:
        if has_wildcard(ref.id, WILDCARD_MULTI) and any(
            matches_trigger_template(ref.id, cid) for cid in changed_ids
        ):
            for binding in enumerate_match_bindings(match_templates, mounted_ids):
                yield _ScheduledCallback(idx, dep, binding, changed_override=())
            return


def _propagate(
    session: AppSession,
    deps: tuple[CallbackSpec, ...],
    working: dict[str, JsonObj],
    initial_triggers: tuple[tuple[str, str], ...],
    *,
    initial_deltas: tuple[_MountedChildrenChange, ...] = (),
) -> tuple[tuple[OutputChange, ...], tuple[str, ...]]:
    index, wildcard_deps = _build_trigger_index(deps)
    frontier = initial_triggers
    deltas = initial_deltas
    changes: list[OutputChange] = []
    blocked_all: list[str] = []
    waves = 0
    max_steps = Config.load().max_cascade_steps

    while frontier or deltas:
        mounted_ids = tuple(working.keys())
        pending = _merge_pending(
            _collect_pending_calls(index, wildcard_deps, frontier, mounted_ids),
            _collect_mount_calls(deps, deltas, mounted_ids),
        )
        runnable_calls, blocked = _split_pending_runnable(pending)
        blocked_all.extend(blocked)
        frontier_set = frozenset(frontier)
        next_frontier: list[tuple[str, str]] = []
        next_deltas: list[_MountedChildrenChange] = []
        wave_counted = False
        for scheduled in runnable_calls:
            call = _build_callback_call(
                scheduled.dep,
                scheduled.binding,
                _LookupContext(
                    working=working,
                    frontier_set=frontier_set,
                    changed_override=scheduled.changed_override,
                ),
            )
            if call is None:
                continue
            if not wave_counted:
                waves += 1
                wave_counted = True
                if waves > max_steps:
                    raise CallbackCycleError(
                        f"cascading callbacks exceeded {max_steps} steps "
                        f"(last: {scheduled.dep.output})"
                    )
            dep_changes, delta = _run_call(session, call, working)
            changes.extend(dep_changes)
            next_frontier.extend((c.id, c.prop) for c in dep_changes)
            if delta.added or delta.removed:
                next_deltas.append(delta)
        frontier = tuple(next_frontier)
        deltas = tuple(next_deltas)

    return tuple(changes), _dedupe_str(blocked_all)


def _merge_pending(
    primary: list[_ScheduledCallback], mount_calls: list[_ScheduledCallback]
) -> list[_ScheduledCallback]:
    merged: dict[tuple[int, ConcreteBinding], _ScheduledCallback] = {
        (c.dep_idx, c.binding): c for c in primary
    }
    for call in mount_calls:
        merged.setdefault((call.dep_idx, call.binding), call)
    return list(merged.values())


def _split_pending_runnable(
    pending: list[_ScheduledCallback],
) -> tuple[list[_ScheduledCallback], tuple[str, ...]]:
    ok: list[_ScheduledCallback] = []
    blocked: list[str] = []
    for call in pending:
        if call.dep.clientside:
            blocked.append(f"{call.dep.output}: clientside")
        else:
            ok.append(call)
    return ok, tuple(blocked)


def _build_callback_call(
    dep: CallbackSpec,
    binding: ConcreteBinding,
    ctx: _LookupContext,
) -> _CallbackCall | None:
    mounted_ids = tuple(ctx.working.keys())
    binding_map = dict(binding)
    resolved_outputs = _resolve_outputs(dep.output_refs, mounted_ids, binding_map)
    if resolved_outputs is None:
        return None
    outputs, flat_outputs = resolved_outputs
    if not flat_outputs:
        return None
    inputs = _resolve_refs(dep.inputs, mounted_ids, binding_map, ctx)
    state = _resolve_refs(dep.state, mounted_ids, binding_map, ctx)
    if inputs is None or state is None:
        return None
    changed = _resolve_changed_prop_ids(inputs, ctx)
    return _CallbackCall(
        dep=dep,
        flat_outputs=flat_outputs,
        body=CallbackBody(
            output=dep.output,
            outputs=outputs,
            inputs=inputs,
            state=state,
            changed_prop_ids=changed,
        ),
    )


def _resolve_outputs(
    output_refs: tuple[OutputRef, ...],
    mounted_ids: Sequence[str],
    binding: Mapping[str, JsonValue],
) -> tuple[tuple[WireOutput, ...], tuple[OutputRef, ...]] | None:
    wire_items: list[WireOutput] = []
    flat_items: list[OutputRef] = []
    for out in output_refs:
        if has_wildcard(out.id, WILDCARD_MULTI):
            matched = tuple(
                OutputRef.model_construct(id=cid, prop=out.prop)
                for cid in match_mounted(out.id, mounted_ids, binding)
            )
            wire_items.append(matched)
            flat_items.extend(matched)
        elif has_wildcard(out.id, WILDCARD_MATCH_ONLY):
            matched_ids = match_mounted(out.id, mounted_ids, binding)
            if not matched_ids:
                return None
            ref = OutputRef.model_construct(id=matched_ids[0], prop=out.prop)
            wire_items.append(ref)
            flat_items.append(ref)
        else:
            ref = OutputRef.model_construct(id=canonical_id(out.id), prop=out.prop)
            wire_items.append(ref)
            flat_items.append(ref)
    return tuple(wire_items), tuple(flat_items)


def _resolve_refs(
    refs: Iterable[PropRef],
    mounted_ids: Sequence[str],
    binding: Mapping[str, JsonValue],
    ctx: _LookupContext,
) -> tuple[WireInput, ...] | None:
    resolved: list[WireInput] = []
    for ref in refs:
        if has_wildcard(ref.id, WILDCARD_MULTI):
            matched = match_mounted(ref.id, mounted_ids, binding)
            resolved.append(tuple(_concrete_prop_ref(cid, ref.prop, ctx) for cid in matched))
        elif has_wildcard(ref.id, WILDCARD_MATCH_ONLY):
            matched = match_mounted(ref.id, mounted_ids, binding)
            if not matched:
                return None
            resolved.append(_concrete_prop_ref(matched[0], ref.prop, ctx))
        else:
            resolved.append(_concrete_prop_ref(canonical_id(ref.id), ref.prop, ctx))
    return tuple(resolved)


def _concrete_prop_ref(id_: str, prop: str, ctx: _LookupContext) -> PropRef:
    key = f"{id_}.{prop}"
    setting = ctx.settings_by_key.get(key)
    value = setting.value if setting else _old_value(id_, prop, ctx.working)
    if prop == "children" and setting is None and value is not None:
        value = _sync_children_tree(value, ctx.working)
    return PropRef.model_construct(id=id_, prop=prop, value=value)


def _resolve_changed_prop_ids(
    inputs: tuple[WireInput, ...], ctx: _LookupContext
) -> tuple[str, ...]:
    if ctx.changed_override is not None:
        return ctx.changed_override
    if ctx.frontier_set:
        matched: list[str] = []
        for item in inputs:
            refs = (item,) if isinstance(item, PropRef) else item
            for ref in refs:
                cid = canonical_id(ref.id)
                if (cid, ref.prop) in ctx.frontier_set:
                    matched.append(f"{cid}.{ref.prop}")
        return tuple(matched)
    if ctx.settings_by_key:
        return tuple(ctx.settings_by_key)
    for item in inputs:
        if isinstance(item, PropRef):
            return (item.key,)
        if item:
            return (item[0].key,)
    return ()


def _run_call(
    session: AppSession,
    call: _CallbackCall,
    working: dict[str, JsonObj],
) -> tuple[tuple[OutputChange, ...], _MountedChildrenChange]:
    response = session.call_callback(call.body)
    dep_changes = _changes_for_response(call.dep, call.flat_outputs, response, working)
    added: list[str] = []
    removed: list[str] = []
    for change in dep_changes:
        delta = _apply_change_to_props(working, change)
        added.extend(delta.added)
        removed.extend(delta.removed)
    return dep_changes, _MountedChildrenChange(added=tuple(added), removed=tuple(removed))


def _apply_change_to_props(
    working: dict[str, JsonObj], change: OutputChange
) -> _MountedChildrenChange:
    working[change.id] = {**working.get(change.id, {}), change.prop: change.after}
    if change.prop != "children":
        return _MountedChildrenChange()

    old_ids = (
        set(props_from_tree(parse_tree(change.before))) - {change.id}
        if change.before is not None
        else set()
    )
    new_mounted = props_from_tree(parse_tree(change.after)) if change.after is not None else {}
    new_mounted.pop(change.id, None)

    removed_ids = tuple(cid for cid in old_ids if cid not in new_mounted)
    for cid in removed_ids:
        working.pop(cid, None)

    added_ids = tuple(cid for cid in new_mounted if cid not in old_ids)
    for child_id, child_props in new_mounted.items():
        working[child_id] = dict(child_props)
    return _MountedChildrenChange(added=added_ids, removed=removed_ids)


def _sync_children_tree(value: JsonValue, working: Mapping[str, JsonObj]) -> JsonValue:
    """Keep `State(..., 'children')` consistent with in-memory `working` props."""
    if isinstance(value, list):
        return [_sync_children_tree(item, working) for item in value]
    if not isinstance(value, dict) or "type" not in value or "props" not in value:
        return value
    raw_props = value["props"]
    if not isinstance(raw_props, dict):
        return value
    props = dict(raw_props)
    raw_id = props.get("id")
    if isinstance(raw_id, (str, Mapping)):
        live = working.get(canonical_id(raw_id))
        if live is not None:
            for key, val in live.items():
                if key != "children" or not isinstance(props.get("children"), (list, dict)):
                    props[key] = val
    if "children" in props:
        props["children"] = _sync_children_tree(props["children"], working)
    return {**value, "props": props}


def _dedupe_str(items: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


def explore(session: AppSession, spec: str) -> list[ExploreResult]:
    """Try every option of one input and collect the outputs.

    `spec` is "id.prop", e.g. "data-dropdown.value". Runs every callback the
    input triggers, once per option.
    """
    id_, prop = split_id_prop(spec)
    current = component_props(session)
    options = options_for(id_, prop, current)
    deps = triggered_by(session, id_, prop)
    if not deps:
        raise CallbackNotFoundError(f"no callback is triggered by {id_}.{prop}")
    runnable, blocked = runnable_callbacks(deps)

    criteria = _ExploreCriteria(
        id_=id_, prop=prop, runnable=tuple(runnable), blocked=blocked, props=current
    )
    return [_explore_option(session, criteria, option) for option in options]


@dataclass(frozen=True, slots=True)
class _ExploreCriteria:
    id_: str
    prop: str
    runnable: tuple[CallbackSpec, ...]
    blocked: tuple[str, ...]
    props: Mapping[str, JsonObj]


def _explore_option(
    session: AppSession, criteria: _ExploreCriteria, option: JsonValue
) -> ExploreResult:
    settings = (InputSetting(id=criteria.id_, prop=criteria.prop, value=option),)
    mounted_ids = tuple(criteria.props.keys())
    outputs: JsonObj = {}
    for dep in criteria.runnable:
        bindings = bindings_for_trigger(
            _template_inputs(dep),
            _match_templates(dep),
            (criteria.id_, criteria.prop),
            mounted_ids,
        )
        ctx = _LookupContext(
            working=criteria.props,
            settings_by_key={setting.key: setting for setting in settings},
            changed_override=(f"{criteria.id_}.{criteria.prop}",),
        )
        merged: JsonObj = {}
        for binding in bindings:
            resp = _invoke_dep(session, dep, ctx, binding=binding)
            merged.update(resp.outputs)
        outputs[dep.output] = merged
    return ExploreResult(
        key=f"{criteria.id_}.{criteria.prop}",
        value=option,
        outputs=outputs,
        not_run=criteria.blocked,
    )


def triggered_by(session: AppSession, id_: str, prop: str) -> list[CallbackSpec]:
    """Every callback that fires when `id.prop` changes."""
    cid = canonical_id(id_)
    return [
        dep
        for dep in session.dependencies_tuple()
        if any(ref.prop == prop and matches_trigger_template(ref.id, cid) for ref in dep.inputs)
    ]


def runnable_callbacks(
    deps: list[CallbackSpec],
) -> tuple[list[CallbackSpec], tuple[str, ...]]:
    """Split callbacks into ones dash-flow can run and ones it cannot (with why)."""
    ok = []
    blocked = []
    for dep in deps:
        if dep.clientside:
            blocked.append(f"{dep.output}: clientside")
        else:
            ok.append(dep)
    return ok, tuple(blocked)


def _check_runnable(dep: CallbackSpec) -> None:
    if dep.clientside:
        raise CallbackNotRunnableError(f"cannot run clientside callback {dep.output!r}")


def _changes_for_response(
    dep: CallbackSpec,
    flat_outputs: tuple[OutputRef, ...],
    response: CallbackResponse,
    current: Mapping[str, JsonObj],
) -> tuple[OutputChange, ...]:
    if response.prevented:
        return ()
    changes = []
    for out in flat_outputs:
        entry = response.outputs.get(out.id)
        if not isinstance(entry, dict) or out.prop not in entry:
            continue
        after = entry[out.prop]
        before = _old_value(out.id, out.prop, current)
        changes.append(
            OutputChange(
                output=dep.output,
                id=out.id,
                prop=out.prop,
                changed=before != after,
                after=after,
                before=before,
            )
        )
    return tuple(changes)


def _old_value(id_: str, prop: str, current: Mapping[str, JsonObj]) -> JsonValue:
    if prop == "id":
        return wire_id(id_)
    props = current.get(id_)
    value = props.get(prop) if isinstance(props, dict) else None
    if value is None and prop == "n_clicks":
        return 0
    return value


def _scalar(value: JsonValue) -> bool:
    return isinstance(value, (str, int, float, bool))


def parse_set_value(raw: str) -> JsonValue:
    """'3' -> 3, 'true' -> True, '[1,2]' -> [1, 2], else the raw string."""
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return raw


def parse_set_specs(specs: list[str]) -> tuple[InputSetting, ...]:
    """['data-dropdown.value=margin'] -> (InputSetting(data-dropdown, value, margin),)"""
    settings = []
    for spec in specs:
        id_, prop, raw = split_set_spec(spec)
        settings.append(InputSetting(id=id_, prop=prop, value=parse_set_value(raw)))
    return tuple(settings)
