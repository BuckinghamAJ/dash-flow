"""Cascading callback wave propagation and dynamic `children` mount/unmount tracking."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import chain
from typing import NamedTuple

from dash_flow.client import AppClient
from dash_flow.engine.call import (
    CallbackCall,
    LookupContext,
    OutputChange,
    split_runnable_callbacks,
)
from dash_flow.errors import CallbackCycleError
from dash_flow.layout import extract_props, parse_tree
from dash_flow.parse import (
    JsonObj,
    MatchValues,
    WildcardKind,
    can_trigger_pattern,
    canonical_id,
    enumerate_match_values,
    find_matching_ids,
    has_wildcard,
    match_values_for_trigger,
)
from dash_flow.types import Callback, OutputRef


class MountDiff(NamedTuple):
    """Component IDs added or removed when a `children` prop changes."""

    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ScheduledCallback:
    """One callback and `MATCH` binding queued to run in a cascade step."""

    callback_idx: int
    callback: Callback
    match_values: MatchValues
    changed_override: tuple[str, ...] | None = None


def is_trigger(callbacks: Sequence[Callback], cid: str, prop: str) -> bool:
    """Whether `(cid, prop)` can trigger any registered callback."""
    for callback in callbacks:
        for ref in callback.inputs:
            if ref.prop != prop:
                continue
            if has_wildcard(ref.id):
                if can_trigger_pattern(ref.id, cid):
                    return True
            elif canonical_id(ref.id) == cid:
                return True
    return False


def is_state(callbacks: Sequence[Callback], cid: str, prop: str) -> bool:
    """Whether `(cid, prop)` is read as `State` by any registered callback."""
    for callback in callbacks:
        for ref in callback.state:
            if ref.prop != prop:
                continue
            if has_wildcard(ref.id):
                if can_trigger_pattern(ref.id, cid):
                    return True
            elif canonical_id(ref.id) == cid:
                return True
    return False


def triggered_callbacks(callbacks: Sequence[Callback], cid: str, prop: str) -> list[Callback]:
    """Every callback that fires when `(cid, prop)` changes, in registration order."""
    matched: list[Callback] = []
    for callback in callbacks:
        for ref in callback.inputs:
            if ref.prop != prop:
                continue
            hit = (
                can_trigger_pattern(ref.id, cid)
                if has_wildcard(ref.id)
                else canonical_id(ref.id) == cid
            )
            if hit:
                matched.append(callback)
                break
    return matched


def output_mounted(out: OutputRef, mounted_ids: Sequence[str], mounted_set: set[str]) -> bool:
    """Whether an output ref targets at least one mounted component."""
    if out.id.startswith("_pages_"):
        return True
    if has_wildcard(out.id):
        return bool(find_matching_ids(out.id, mounted_ids))
    return out.id in mounted_set


def _collect_triggered_calls(
    callbacks: Sequence[Callback],
    changed_props: tuple[tuple[str, str], ...],
    mounted_ids: Sequence[str],
) -> list[ScheduledCallback]:
    ordered: dict[tuple[int, MatchValues], ScheduledCallback] = {}
    for trigger_id, trigger_prop in changed_props:
        for idx, callback in enumerate(callbacks):
            _record_trigger_matches(idx, callback, (trigger_id, trigger_prop), mounted_ids, ordered)
    return [ordered[key] for key in sorted(ordered, key=lambda item: item[0])]


def _record_trigger_matches(
    idx: int,
    callback: Callback,
    trigger: tuple[str, str],
    mounted_ids: Sequence[str],
    ordered: dict[tuple[int, MatchValues], ScheduledCallback],
) -> None:
    trigger_id, trigger_prop = trigger
    if not callback.pattern_matching:
        if any(
            ref.prop == trigger_prop and canonical_id(ref.id) == trigger_id
            for ref in callback.inputs
        ):
            ordered.setdefault((idx, ()), ScheduledCallback(idx, callback, ()))
        return
    bindings = match_values_for_trigger(
        callback.template_inputs(),
        callback.match_templates(),
        trigger,
        mounted_ids,
    )
    for binding in bindings:
        ordered.setdefault((idx, binding), ScheduledCallback(idx, callback, binding))


def _collect_mount_calls(
    callbacks: Sequence[Callback],
    mount_diffs: tuple[MountDiff, ...],
    mounted_ids: Sequence[str],
) -> list[ScheduledCallback]:
    added = tuple(dict.fromkeys(cid for diff in mount_diffs for cid in diff.added))
    removed = tuple(dict.fromkeys(cid for diff in mount_diffs for cid in diff.removed))
    if not added and not removed:
        return []
    changed_ids = (*added, *removed)
    mounted_set = set(mounted_ids)
    ordered: dict[tuple[int, MatchValues], ScheduledCallback] = {}
    for call in _iter_mount_calls(callbacks, added, changed_ids, mounted_ids, mounted_set):
        ordered.setdefault((call.callback_idx, call.match_values), call)
    return [ordered[key] for key in sorted(ordered, key=lambda item: item[0])]


def _iter_mount_calls(
    callbacks: Sequence[Callback],
    added: tuple[str, ...],
    changed_ids: tuple[str, ...],
    mounted_ids: Sequence[str],
    mounted_set: set[str],
) -> Iterator[ScheduledCallback]:
    for idx, callback in enumerate(callbacks):
        if "_pages_content" in callback.output:
            continue
        if not callback.pattern_matching:
            if not callback.prevent_initial_call and added:
                added_set = {cid for cid in added if not cid.startswith("_pages_")}
                if any(canonical_id(ref.id) in added_set for ref in callback.inputs):
                    yield ScheduledCallback(idx, callback, (), changed_override=())
            continue
        if not callback.prevent_initial_call and added:
            yield from _on_wildcard_mount_calls(idx, callback, added, mounted_ids)
        if any(
            has_wildcard(ref.id, (WildcardKind.ALL, WildcardKind.ALLSMALLER))
            for ref in callback.inputs
        ):
            yield from _on_multi_membership_calls(
                idx, callback, changed_ids, mounted_ids, mounted_set
            )


def _on_wildcard_mount_calls(
    idx: int,
    callback: Callback,
    added: tuple[str, ...],
    mounted_ids: Sequence[str],
) -> Iterable[ScheduledCallback]:
    template_inputs = callback.template_inputs()
    match_templates = callback.match_templates()
    for cid in added:
        if cid.startswith("_pages_"):
            continue
        for ref_id, ref_prop in template_inputs:
            if not can_trigger_pattern(ref_id, cid):
                continue
            for binding in match_values_for_trigger(
                template_inputs, match_templates, (cid, ref_prop), mounted_ids
            ):
                yield ScheduledCallback(idx, callback, binding, changed_override=())


def _on_multi_membership_calls(
    idx: int,
    callback: Callback,
    changed_ids: tuple[str, ...],
    mounted_ids: Sequence[str],
    mounted_set: set[str],
) -> Iterable[ScheduledCallback]:
    if not any(output_mounted(out, mounted_ids, mounted_set) for out in callback.outputs):
        return
    multi_input_ids = tuple(
        ref.id
        for ref in callback.inputs
        if has_wildcard(ref.id, (WildcardKind.ALL, WildcardKind.ALLSMALLER))
    )
    if any(can_trigger_pattern(ref_id, cid) for ref_id in multi_input_ids for cid in changed_ids):
        for binding in enumerate_match_values(callback.match_templates(), mounted_ids):
            yield ScheduledCallback(idx, callback, binding, changed_override=())


def apply_change_to_page_props(page_props: dict[str, JsonObj], change: OutputChange) -> MountDiff:
    """Apply one callback output change to `page_props`, tracking mounted/unmounted IDs."""
    page_props[change.id] = {**page_props.get(change.id, {}), change.prop: change.after}
    if change.prop != "children":
        return MountDiff()

    old_ids = (
        set(extract_props((parse_tree(change.before),))) - {change.id}
        if change.before is not None
        else set()
    )
    new_mounted = extract_props((parse_tree(change.after),)) if change.after is not None else {}
    new_mounted.pop(change.id, None)

    removed_ids = tuple(cid for cid in old_ids if cid not in new_mounted)
    for cid in removed_ids:
        page_props.pop(cid, None)

    added_ids = tuple(cid for cid in new_mounted if cid not in old_ids)
    for child_id, child_props in new_mounted.items():
        page_props[child_id] = dict(child_props)
    return MountDiff(added=added_ids, removed=removed_ids)


def run_call(
    client: AppClient,
    call: CallbackCall,
    page_props: dict[str, JsonObj],
) -> tuple[tuple[OutputChange, ...], MountDiff]:
    """Execute one resolved callback and fold its output changes into `page_props`."""
    response = client.call_callback(call.request)
    callback_changes = call.diff_response(response, page_props)
    added: list[str] = []
    removed: list[str] = []
    for change in callback_changes:
        diff = apply_change_to_page_props(page_props, change)
        added.extend(diff.added)
        removed.extend(diff.removed)
    return callback_changes, MountDiff(added=tuple(added), removed=tuple(removed))


def _merge_scheduled(
    triggered: Iterable[ScheduledCallback], mount_calls: Iterable[ScheduledCallback]
) -> Iterator[ScheduledCallback]:
    seen: set[tuple[int, MatchValues]] = set()
    for call in chain(triggered, mount_calls):
        key = (call.callback_idx, call.match_values)
        if key not in seen:
            seen.add(key)
            yield call


def propagate(
    client: AppClient,
    page_props: dict[str, JsonObj],
    initial_changed_props: tuple[tuple[str, str], ...],
    *,
    initial_mount_diffs: tuple[MountDiff, ...] = (),
    max_cascade_steps: int | None = None,
) -> tuple[tuple[OutputChange, ...], tuple[str, ...]]:
    """Run triggered callbacks and downstream cascades until quiescence."""
    callbacks = client.callbacks()
    changed_props = initial_changed_props
    mount_diffs = initial_mount_diffs
    changes: list[OutputChange] = []
    skipped_all: list[str] = []
    step = 0
    step_limit = max_cascade_steps if max_cascade_steps is not None else client.max_cascade_steps

    while changed_props or mount_diffs:
        mounted_ids = tuple(page_props.keys())
        callbacks_to_run = _merge_scheduled(
            _collect_triggered_calls(callbacks, changed_props, mounted_ids),
            _collect_mount_calls(callbacks, mount_diffs, mounted_ids),
        )
        runnable, skipped = split_runnable_callbacks(callbacks_to_run, lambda item: item.callback)
        skipped_all.extend(skipped)
        changed_set = frozenset(changed_props)
        next_changed_props: list[tuple[str, str]] = []
        next_mount_diffs: list[MountDiff] = []
        step_counted = False
        for scheduled in runnable:
            call = CallbackCall.build(
                scheduled.callback,
                scheduled.match_values,
                LookupContext(
                    page_props=page_props,
                    changed_props=changed_set,
                    changed_override=scheduled.changed_override,
                ),
            )
            if call is None:
                continue
            if not step_counted:
                step += 1
                step_counted = True
                if step > step_limit:
                    raise CallbackCycleError(
                        f"cascading callbacks exceeded {step_limit} steps "
                        f"(last: {scheduled.callback.output})"
                    )
            callback_changes, diff = run_call(client, call, page_props)
            changes.extend(callback_changes)
            next_changed_props.extend((c.id, c.prop) for c in callback_changes)
            if diff.added or diff.removed:
                next_mount_diffs.append(diff)
        changed_props = tuple(next_changed_props)
        mount_diffs = tuple(next_mount_diffs)

    return tuple(changes), tuple(dict.fromkeys(skipped_all))
