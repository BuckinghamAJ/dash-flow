"""Run callbacks headlessly and report their output.

Builds the `/_dash-update-component` request body correctly (single or
multi-output), fills input values from the app's current layout unless you
override them.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from dash_flow.config import Config
from dash_flow.errors import (
    CallbackCycleError,
    CallbackNotFoundError,
    CallbackNotRunnableError,
    ParseError,
)
from dash_flow.layout import component_props, options_for, props_from_tree
from dash_flow.load import AppSession
from dash_flow.models import (
    CallbackBody,
    CallbackResponse,
    CallbackSpec,
    JsonObj,
    JsonValue,
    PropRef,
    parse_tree,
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
    return _invoke_dep(
        session,
        dep,
        settings,
        props=props,
        changed_prop_ids=changed_prop_ids,
    )


def _invoke_dep(
    session: AppSession,
    dep: CallbackSpec,
    settings: tuple[InputSetting, ...] = (),
    *,
    props: Mapping[str, JsonObj] | None = None,
    changed_prop_ids: tuple[str, ...] | None = None,
) -> CallbackResponse:
    _check_runnable(dep)
    settings_by_key = {setting.key: setting for setting in settings}

    current = component_props(session) if props is None else props
    inputs = tuple(_value(ref, settings_by_key, current) for ref in dep.inputs)
    state = tuple(_value(ref, settings_by_key, current) for ref in dep.state)
    changed = (
        changed_prop_ids
        if changed_prop_ids is not None
        else (tuple(settings_by_key) or ((inputs[0].key,) if inputs else ()))
    )

    return session.call_callback(
        CallbackBody(
            output=dep.output,
            inputs=inputs,
            state=state,
            changed_prop_ids=changed,
        )
    )


def apply_setting(
    session: AppSession,
    setting: InputSetting,
    *,
    path: str | None = None,
    props: Mapping[str, JsonObj] | None = None,
) -> SetResult:
    """Apply a typed InputSetting, run triggered callbacks and cascades, report changes."""
    deps = session.dependencies_tuple()
    is_trigger = any(
        isinstance(ref.id, str) and ref.id == setting.id and ref.prop == setting.prop
        for dep in deps
        for ref in dep.inputs
    )
    if not is_trigger and not _is_callback_state(deps, setting.id, setting.prop):
        raise CallbackNotFoundError(f"no callback is triggered by {setting.key}")

    working = component_props(session, path=path) if props is None else dict(props)
    from_value = _old_value(setting.id, setting.prop, working)
    working[setting.id] = {**working.get(setting.id, {}), setting.prop: setting.value}

    if not is_trigger:
        return SetResult(
            key=setting.key,
            from_value=from_value,
            to_value=setting.value,
            outputs=(),
            not_run=(),
        )

    changes, blocked = _propagate(session, deps, working, ((setting.id, setting.prop),))

    return SetResult(
        key=setting.key,
        from_value=from_value,
        to_value=setting.value,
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
    initial_deps = [dep for dep in deps if _is_initial_for_page(dep, working)]
    runnable, blocked = runnable_callbacks(initial_deps)

    changes: list[OutputChange] = []
    cascade_triggers: list[tuple[str, str]] = []
    for dep in runnable:
        dep_changes = _run_and_apply(session, dep, working, changed_prop_ids=())
        changes.extend(dep_changes)
        cascade_triggers.extend((c.id, c.prop) for c in dep_changes)

    if not cascade_triggers:
        return tuple(changes), blocked

    more_changes, more_blocked = _propagate(session, deps, working, tuple(cascade_triggers))
    changes.extend(more_changes)
    return tuple(changes), _dedupe_str((*blocked, *more_blocked))


def _is_initial_for_page(dep: CallbackSpec, props: Mapping[str, JsonObj]) -> bool:
    if dep.prevent_initial_call or "_pages_content" in dep.output or not dep.inputs:
        return False
    return all(
        isinstance(ref.id, str) and not ref.id.startswith("_pages_") and ref.id in props
        for ref in dep.inputs
    )


def _is_callback_state(deps: tuple[CallbackSpec, ...], id_: str, prop: str) -> bool:
    return any(
        isinstance(ref.id, str) and ref.id == id_ and ref.prop == prop
        for dep in deps
        for ref in dep.state
    )


type TriggerIndex = dict[tuple[str, str], tuple[tuple[int, CallbackSpec], ...]]


def _build_trigger_index(deps: tuple[CallbackSpec, ...]) -> TriggerIndex:
    buckets: dict[tuple[str, str], list[tuple[int, CallbackSpec]]] = {}
    for idx, dep in enumerate(deps):
        seen_keys: set[tuple[str, str]] = set()
        for ref in dep.inputs:
            if isinstance(ref.id, str):
                key = (ref.id, ref.prop)
                if key not in seen_keys:
                    seen_keys.add(key)
                    buckets.setdefault(key, []).append((idx, dep))
    return {key: tuple(entries) for key, entries in buckets.items()}


def _deps_for_frontier(
    index: TriggerIndex, frontier: tuple[tuple[str, str], ...]
) -> list[CallbackSpec]:
    if len(frontier) == 1:
        return [dep for _, dep in index.get(frontier[0], ())]
    matched: dict[int, CallbackSpec] = {}
    for trigger in frontier:
        for idx, dep in index.get(trigger, ()):
            matched[idx] = dep
    if len(matched) <= 1:
        return list(matched.values())
    return [dep for _, dep in sorted(matched.items())]


def _propagate(
    session: AppSession,
    deps: tuple[CallbackSpec, ...],
    working: dict[str, JsonObj],
    initial_triggers: tuple[tuple[str, str], ...],
) -> tuple[tuple[OutputChange, ...], tuple[str, ...]]:
    index = _build_trigger_index(deps)
    frontier = initial_triggers
    changes: list[OutputChange] = []
    blocked_all: list[str] = []
    steps = 0
    max_steps = Config.load().max_cascade_steps

    while frontier:
        runnable, blocked = runnable_callbacks(_deps_for_frontier(index, frontier))
        blocked_all.extend(blocked)
        frontier_set = set(frontier)
        next_frontier: list[tuple[str, str]] = []
        for dep in runnable:
            steps += 1
            if steps > max_steps:
                raise CallbackCycleError(
                    f"cascading callbacks exceeded {max_steps} steps (last: {dep.output})"
                )
            changed_ids = _changed_keys_for(dep, frontier_set)
            dep_changes = _run_and_apply(session, dep, working, changed_prop_ids=changed_ids)
            changes.extend(dep_changes)
            next_frontier.extend((c.id, c.prop) for c in dep_changes)
        frontier = tuple(next_frontier)

    return tuple(changes), _dedupe_str(blocked_all)


def _changed_keys_for(dep: CallbackSpec, frontier_set: set[tuple[str, str]]) -> tuple[str, ...]:
    return tuple(
        ref.key
        for ref in dep.inputs
        if isinstance(ref.id, str) and (ref.id, ref.prop) in frontier_set
    )


def _run_and_apply(
    session: AppSession,
    dep: CallbackSpec,
    working: dict[str, JsonObj],
    *,
    changed_prop_ids: tuple[str, ...],
) -> tuple[OutputChange, ...]:
    response = _invoke_dep(session, dep, (), props=working, changed_prop_ids=changed_prop_ids)
    dep_changes = _changes_for_response(dep, response, working)
    for change in dep_changes:
        _apply_change_to_props(working, change)
    return dep_changes


def _apply_change_to_props(working: dict[str, JsonObj], change: OutputChange) -> None:
    working[change.id] = {**working.get(change.id, {}), change.prop: change.after}
    if change.prop == "children" and change.after is not None:
        mounted = props_from_tree(parse_tree(change.after))
        for child_id, child_props in mounted.items():
            working[child_id] = dict(child_props)


def _dedupe_str(items: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


def explore(session: AppSession, spec: str) -> list[ExploreResult]:
    """Try every option of one input and collect the outputs.

    `spec` is "id.prop", e.g. "data-dropdown.value". Runs every callback the
    input triggers, once per option.
    """
    id_, _, prop = spec.rpartition(".")
    if not id_:
        raise ParseError(f"explore expects id.prop, got {spec!r}")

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
    outputs: JsonObj = {
        dep.output: _invoke_dep(session, dep, settings, props=criteria.props).outputs
        for dep in criteria.runnable
    }
    return ExploreResult(
        key=f"{criteria.id_}.{criteria.prop}",
        value=option,
        outputs=outputs,
        not_run=criteria.blocked,
    )


def triggered_by(session: AppSession, id_: str, prop: str) -> list[CallbackSpec]:
    """Every callback that fires when `id.prop` changes."""
    return [
        dep
        for dep in session.dependencies_tuple()
        if any(ref.id == id_ and ref.prop == prop for ref in dep.inputs)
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
        elif dep.pattern_matching:
            blocked.append(f"{dep.output}: pattern matching")
        else:
            ok.append(dep)
    return ok, tuple(blocked)


def _check_runnable(dep: CallbackSpec) -> None:
    if dep.clientside:
        raise CallbackNotRunnableError(f"cannot run clientside callback {dep.output!r}")
    if dep.pattern_matching:
        raise CallbackNotRunnableError(
            f"cannot run pattern-matching callback {dep.output!r} (v1 limitation)"
        )


def _changes_for_response(
    dep: CallbackSpec,
    response: CallbackResponse,
    current: Mapping[str, JsonObj],
) -> tuple[OutputChange, ...]:
    if response.prevented:
        return ()
    changes = []
    for out in dep.output_refs:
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


def _value(
    ref: PropRef,
    settings_by_key: dict[str, InputSetting],
    current: Mapping[str, JsonObj],
) -> PropRef:
    """One input/state with its `value` filled in."""
    if not isinstance(ref.id, str):
        raise CallbackNotRunnableError(f"cannot fill value for pattern-matching ref {ref.key}")
    setting = settings_by_key.get(ref.key)
    value = setting.value if setting else _old_value(ref.id, ref.prop, current)
    return PropRef.model_construct(id=ref.id, prop=ref.prop, value=value)


def _old_value(id_: str, prop: str, current: Mapping[str, JsonObj]) -> JsonValue:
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
        key, sep, raw = spec.partition("=")
        if not sep:
            raise ParseError(f"set expects id.prop=value, got {spec!r}")
        id_, _, prop = key.rpartition(".")
        if not id_:
            raise ParseError(f"set expects id.prop=value, got {spec!r}")
        settings.append(InputSetting(id=id_, prop=prop, value=parse_set_value(raw)))
    return tuple(settings)
