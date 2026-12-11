"""Pure-Python pipe steps (`goto`, `set_prop`, `click`, `expect`, ...) for `Flow`."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from enum import Enum, auto

from dash_flow.errors import ParseError
from dash_flow.invoke import InputSetting, OutputChange, apply_setting
from dash_flow.models import JsonValue
from dash_flow.pattern import canonical_id, split_id_prop
from dash_flow.state import SessionState
from dash_flow.testing.flow import (
    Flow,
    Step,
    StepRecord,
    apply_initial,
    apply_prop_updates_if_flat,
    short_repr,
    summarize_changes,
)


class _Unset(Enum):
    VALUE = auto()


@dataclass(frozen=True, slots=True)
class Matcher:
    """Named predicate for readable `expect(...)` failures."""

    predicate: Callable[[JsonValue], bool]
    label: str


matches = Matcher


def goto(path: str, *, run_initial: bool = True) -> Step:
    """Navigate the flow to `path` and optionally run its initial callbacks."""
    desc = f"goto({path!r})"

    def _run(current: Flow) -> Flow:
        return apply_initial(
            replace(current, path=path),
            description=desc,
            run_initial=run_initial,
        )

    return _run


def set_prop(target: str, value: JsonValue) -> Step:
    """Set `"id.prop"` to `value`, run triggered & cascading callbacks, and record state."""
    desc = f"set_prop({target!r}, {short_repr(value)})"

    def _run(current: Flow) -> Flow:
        next_flow, summary = _apply_prop_update(current, target, value)
        return next_flow.record(desc, summary)

    return _run


def click(component_id: str | Mapping[str, JsonValue], *, times: int = 1) -> Step:
    """Increment `component_id.n_clicks` by 1 (`times` times), running callbacks per click."""
    cid = canonical_id(component_id)
    desc = f"click({cid!r}, times={times})"
    target = f"{cid}.n_clicks"

    def _run(current: Flow) -> Flow:
        if times < 1:
            raise ParseError(f"click times must be >= 1, got {times}")
        next_flow = current
        all_changes: list[OutputChange] = []
        summaries: list[str] = []
        for _ in range(times):
            clicks = next_flow.get(target)
            current_clicks = 0 if clicks is None else clicks
            if not isinstance(current_clicks, int) or isinstance(current_clicks, bool):
                raise ParseError(f"expected integer n_clicks on {target}, got {clicks!r}")
            next_flow, summary = _apply_prop_update(next_flow, target, current_clicks + 1)
            summaries.append(summary)
            all_changes.extend(next_flow.last_changes)
        final_flow = replace(
            next_flow,
            last_changes=tuple(all_changes),
            history=(*current.history, StepRecord(desc, "; ".join(summaries))),
        )
        return final_flow.inherit_props_cache(next_flow)

    return _run


def reset(*, run_initial: bool = True) -> Step:
    """Clear remembered session state back to the initial layout on the current page."""

    def _run(current: Flow) -> Flow:
        cleared = replace(current, state=SessionState(), last_changes=(), last_not_run=())
        return apply_initial(cleared, description="reset()", run_initial=run_initial)

    return _run


def expect(target: str, expected: JsonValue | Matcher) -> Step:
    """Assert that `target` (`id.prop` or nested path) matches `expected`."""
    expected_str = expected.label if isinstance(expected, Matcher) else short_repr(expected)
    desc = f"expect({target!r}, {expected_str})"

    def _run(current: Flow) -> Flow:
        found, actual = current.resolve(target)
        if not found:
            current.fail(desc, f"Target {target!r} not found on page {current.path!r}")
        _check_match(current, desc, actual, expected)
        return current.record(desc, "ok")

    return _run


def expect_changed(target: str, expected: JsonValue | Matcher | _Unset = _Unset.VALUE) -> Step:
    """Assert that `id.prop` changed during the previous action step."""
    if isinstance(expected, _Unset):
        desc = f"expect_changed({target!r})"
    else:
        expected_str = expected.label if isinstance(expected, Matcher) else short_repr(expected)
        desc = f"expect_changed({target!r}, {expected_str})"

    def _run(current: Flow) -> Flow:
        cid, prop = split_id_prop(target)
        canonical_target = f"{cid}.{prop}"
        last = _last_change_for(current.last_changes, canonical_target)
        if last is None:
            changed_list = ", ".join(f"{c.id}.{c.prop}" for c in current.last_changes if c.changed)
            current.fail(
                desc,
                f"Expected {target!r} to change in the last step\n"
                f"Changed outputs: {changed_list or 'none'}",
            )
        if not isinstance(expected, _Unset):
            _check_match(current, desc, last.after, expected)
        return current.record(desc, "ok")

    return _run


def expect_unchanged(target: str) -> Step:
    """Assert that `id.prop` did NOT change during the previous action step."""
    desc = f"expect_unchanged({target!r})"

    def _run(current: Flow) -> Flow:
        cid, prop = split_id_prop(target)
        canonical_target = f"{cid}.{prop}"
        last = _last_change_for(current.last_changes, canonical_target)
        if last is not None:
            current.fail(
                desc,
                f"Expected {target!r} to stay unchanged\n"
                f"Changed: {last.before!r} -> {last.after!r}",
            )
        return current.record(desc, "ok")

    return _run


def _expect_presence(component_id: str | Mapping[str, JsonValue], *, present: bool) -> Step:
    cid = canonical_id(component_id)
    fn = "expect_present" if present else "expect_absent"
    desc = f"{fn}({cid!r})"
    verb = "present" if present else "absent"

    def _run(current: Flow) -> Flow:
        if current.has_component(cid) != present:
            current.fail(desc, f"Expected component {cid!r} to be {verb} on {current.path!r}")
        return current.record(desc, "ok")

    return _run


def expect_present(component_id: str | Mapping[str, JsonValue]) -> Step:
    """Assert that `component_id` exists on the active page or shell."""
    return _expect_presence(component_id, present=True)


def expect_absent(component_id: str | Mapping[str, JsonValue]) -> Step:
    """Assert that `component_id` does not exist on the active page or shell."""
    return _expect_presence(component_id, present=False)


def check(predicate: Callable[[Flow], bool], label: str) -> Step:
    """Assert an arbitrary predicate against the entire Flow."""
    desc = f"check({label!r})"

    def _run(current: Flow) -> Flow:
        if not predicate(current):
            current.fail(desc, f"Predicate failed: {label}")
        return current.record(desc, "ok")

    return _run


def _last_change_for(changes: tuple[OutputChange, ...], target: str) -> OutputChange | None:
    return next(
        (c for c in reversed(changes) if f"{c.id}.{c.prop}" == target and c.changed),
        None,
    )


def _apply_prop_update(current: Flow, target: str, value: JsonValue) -> tuple[Flow, str]:
    id_, prop = split_id_prop(target)
    setting = InputSetting(id=id_, prop=prop, value=value)
    prev_props = current.cached_props()
    result = apply_setting(current.app_session(), setting, path=current.path, props=prev_props)
    updates: list[tuple[str, str, JsonValue]] = [(id_, prop, value)]
    updates.extend((c.id, c.prop, c.after) for c in result.outputs)
    next_state = current.state.with_updates(updates)
    summary_parts = [f"{id_}.{prop}={short_repr(value)}"]
    if result.outputs:
        summary_parts.append(summarize_changes(result.outputs))
    next_flow = replace(
        current,
        state=next_state,
        last_changes=result.outputs,
        last_not_run=result.not_run,
    )
    updated_props = apply_prop_updates_if_flat(prev_props, updates)
    if updated_props is not None:
        next_flow.with_cached_props(updated_props)
    return next_flow, ", ".join(summary_parts)


def _check_match(
    current: Flow,
    step_desc: str,
    actual: JsonValue,
    expected: JsonValue | Matcher,
) -> None:
    if isinstance(expected, Matcher):
        if not expected.predicate(actual):
            current.fail(step_desc, f"Expected: {expected.label}\nActual:   {actual!r}")
        return
    if actual != expected:
        current.fail(step_desc, f"Expected: {expected!r}\nActual:   {actual!r}")
