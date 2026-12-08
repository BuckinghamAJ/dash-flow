"""Pure-Python pipe steps (`goto`, `set_prop`, `click`, `expect`, ...) for `Flow`."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum, auto

from dash_interaction_json.errors import ParseError
from dash_interaction_json.invoke import InputSetting, OutputChange, apply_setting
from dash_interaction_json.models import JsonValue
from dash_interaction_json.state import SessionState
from dash_interaction_json.testing.flow import (
    Flow,
    Step,
    StepRecord,
    apply_initial,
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


def matches(predicate: Callable[[JsonValue], bool], label: str) -> Matcher:
    """Build a Matcher for `expect(...)` or `expect_changed(...)`."""
    return Matcher(predicate=predicate, label=label)


@dataclass(frozen=True, slots=True)
class _GotoStep:
    path: str
    run_initial: bool = True

    def describe(self) -> str:
        return f"goto({self.path!r})"

    def run(self, current: Flow) -> Flow:
        return apply_initial(
            replace(current, path=self.path),
            description=self.describe(),
            run_initial=self.run_initial,
        )


def goto(path: str, *, run_initial: bool = True) -> Step:
    """Navigate the flow to `path` and optionally run its initial callbacks."""
    return _GotoStep(path=path, run_initial=run_initial)


@dataclass(frozen=True, slots=True)
class _SetPropStep:
    target: str
    value: JsonValue

    def describe(self) -> str:
        return f"set_prop({self.target!r}, {short_repr(self.value)})"

    def run(self, current: Flow) -> Flow:
        next_flow, summary = _apply_prop_update(current, self.target, self.value)
        return replace(
            next_flow,
            history=(*current.history, StepRecord(self.describe(), summary)),
        )


def set_prop(target: str, value: JsonValue) -> Step:
    """Set `"id.prop"` to `value`, run triggered & cascading callbacks, and record state."""
    return _SetPropStep(target=target, value=value)


@dataclass(frozen=True, slots=True)
class _ClickStep:
    component_id: str
    times: int = 1

    def describe(self) -> str:
        return f"click({self.component_id!r}, times={self.times})"

    def run(self, current: Flow) -> Flow:
        if self.times < 1:
            raise ParseError(f"click times must be >= 1, got {self.times}")
        next_flow = current
        all_changes: list[OutputChange] = []
        summaries: list[str] = []
        target = f"{self.component_id}.n_clicks"
        for _ in range(self.times):
            clicks = next_flow.get(target)
            current_clicks = 0 if clicks is None else clicks
            if not isinstance(current_clicks, int) or isinstance(current_clicks, bool):
                raise ParseError(f"expected integer n_clicks on {target}, got {clicks!r}")
            next_flow, summary = _apply_prop_update(next_flow, target, current_clicks + 1)
            summaries.append(summary)
            all_changes.extend(next_flow.last_changes)
        return replace(
            next_flow,
            last_changes=tuple(all_changes),
            history=(*current.history, StepRecord(self.describe(), "; ".join(summaries))),
        )


def click(component_id: str, *, times: int = 1) -> Step:
    """Increment `component_id.n_clicks` by 1 (`times` times), running callbacks per click."""
    return _ClickStep(component_id=component_id, times=times)


@dataclass(frozen=True, slots=True)
class _ResetStep:
    run_initial: bool = True

    def describe(self) -> str:
        return "reset()"

    def run(self, current: Flow) -> Flow:
        cleared = replace(current, state=SessionState(), last_changes=(), last_not_run=())
        return apply_initial(
            cleared,
            description=self.describe(),
            run_initial=self.run_initial,
        )


def reset(*, run_initial: bool = True) -> Step:
    """Clear remembered session state back to the initial layout on the current page."""
    return _ResetStep(run_initial=run_initial)


@dataclass(frozen=True, slots=True)
class _ExpectStep:
    target: str
    expected: JsonValue | Matcher

    def describe(self) -> str:
        expected_str = (
            self.expected.label if isinstance(self.expected, Matcher) else short_repr(self.expected)
        )
        return f"expect({self.target!r}, {expected_str})"

    def run(self, current: Flow) -> Flow:
        found, actual = current.resolve(self.target)
        if not found:
            current.fail(
                self.describe(),
                f"Target {self.target!r} not found on page {current.path!r}",
            )
        _check_match(current, self.describe(), actual, self.expected)
        return current.record(self.describe(), "ok")


def expect(target: str, expected: JsonValue | Matcher) -> Step:
    """Assert that `target` (`id.prop` or nested path) matches `expected`."""
    return _ExpectStep(target=target, expected=expected)


@dataclass(frozen=True, slots=True)
class _ExpectChangedStep:
    target: str
    expected: JsonValue | Matcher | _Unset = _Unset.VALUE

    def describe(self) -> str:
        if isinstance(self.expected, _Unset):
            return f"expect_changed({self.target!r})"
        expected_str = (
            self.expected.label if isinstance(self.expected, Matcher) else short_repr(self.expected)
        )
        return f"expect_changed({self.target!r}, {expected_str})"

    def run(self, current: Flow) -> Flow:
        _split_id_prop(self.target)
        last = _last_change_for(current.last_changes, self.target)
        if last is None:
            changed_list = ", ".join(f"{c.id}.{c.prop}" for c in current.last_changes if c.changed)
            current.fail(
                self.describe(),
                f"Expected {self.target!r} to change in the last step\n"
                f"Changed outputs: {changed_list or 'none'}",
            )
        if not isinstance(self.expected, _Unset):
            _check_match(current, self.describe(), last.after, self.expected)
        return current.record(self.describe(), "ok")


def expect_changed(target: str, expected: JsonValue | Matcher | _Unset = _Unset.VALUE) -> Step:
    """Assert that `id.prop` changed during the previous action step."""
    return _ExpectChangedStep(target=target, expected=expected)


@dataclass(frozen=True, slots=True)
class _ExpectUnchangedStep:
    target: str

    def describe(self) -> str:
        return f"expect_unchanged({self.target!r})"

    def run(self, current: Flow) -> Flow:
        _split_id_prop(self.target)
        last = _last_change_for(current.last_changes, self.target)
        if last is not None:
            current.fail(
                self.describe(),
                f"Expected {self.target!r} to stay unchanged\n"
                f"Changed: {last.before!r} -> {last.after!r}",
            )
        return current.record(self.describe(), "ok")


def expect_unchanged(target: str) -> Step:
    """Assert that `id.prop` did NOT change during the previous action step."""
    return _ExpectUnchangedStep(target=target)


@dataclass(frozen=True, slots=True)
class _ExpectPresenceStep:
    component_id: str
    present: bool

    def describe(self) -> str:
        fn = "expect_present" if self.present else "expect_absent"
        return f"{fn}({self.component_id!r})"

    def run(self, current: Flow) -> Flow:
        exists = current.has_component(self.component_id)
        if exists != self.present:
            verb = "present" if self.present else "absent"
            current.fail(
                self.describe(),
                f"Expected component {self.component_id!r} to be {verb} on {current.path!r}",
            )
        return current.record(self.describe(), "ok")


def expect_present(component_id: str) -> Step:
    """Assert that `component_id` exists on the active page or shell."""
    return _ExpectPresenceStep(component_id=component_id, present=True)


def expect_absent(component_id: str) -> Step:
    """Assert that `component_id` does not exist on the active page or shell."""
    return _ExpectPresenceStep(component_id=component_id, present=False)


@dataclass(frozen=True, slots=True)
class _CheckStep:
    predicate: Callable[[Flow], bool]
    label: str

    def describe(self) -> str:
        return f"check({self.label!r})"

    def run(self, current: Flow) -> Flow:
        if not self.predicate(current):
            current.fail(self.describe(), f"Predicate failed: {self.label}")
        return current.record(self.describe(), "ok")


def check(predicate: Callable[[Flow], bool], label: str) -> Step:
    """Assert an arbitrary predicate against the entire Flow."""
    return _CheckStep(predicate=predicate, label=label)


def _last_change_for(changes: tuple[OutputChange, ...], target: str) -> OutputChange | None:
    return next(
        (c for c in reversed(changes) if f"{c.id}.{c.prop}" == target and c.changed),
        None,
    )


def _split_id_prop(target: str) -> tuple[str, str]:
    id_, sep, prop = target.rpartition(".")
    if not sep or not id_ or not prop:
        raise ParseError(f"expected 'id.prop', got {target!r}")
    return id_, prop


def _apply_prop_update(current: Flow, target: str, value: JsonValue) -> tuple[Flow, str]:
    id_, prop = _split_id_prop(target)
    setting = InputSetting(id=id_, prop=prop, value=value)
    result = apply_setting(current.app_session(), setting, cascade=True, path=current.path)
    next_state = current.state.with_output(id_, prop, value)
    for change in result.outputs:
        next_state = next_state.with_output(change.id, change.prop, change.after)
    summary_parts = [f"{target}={short_repr(value)}"]
    if result.outputs:
        summary_parts.append(summarize_changes(result.outputs))
    next_flow = replace(
        current,
        state=next_state,
        last_changes=result.outputs,
        last_not_run=result.not_run,
    )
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
