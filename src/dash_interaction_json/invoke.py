"""Run callbacks headlessly and report their output.

Builds the `/_dash-update-component` request body correctly (single or
multi-output), fills input values from the app's current layout unless you
override them.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field

from dash_interaction_json.errors import (
    CallbackNotFoundError,
    CallbackNotRunnableError,
    ParseError,
)
from dash_interaction_json.layout import component_props, options_for
from dash_interaction_json.load import AppSession
from dash_interaction_json.models import (
    CallbackBody,
    CallbackResponse,
    CallbackSpec,
    JsonObj,
    JsonValue,
    PropRef,
)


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
    """What `dij set` reports: the change and everything it affected."""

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
    """One option tried by `dij explore`, with everything it produced."""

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
) -> CallbackResponse:
    """Run the callback whose output id contains `output`, return its response.

    Inputs not named in `settings` use the values currently in the app's layout.
    """
    dep = session.find_callback(output)
    _check_runnable(dep)
    settings_by_key = {setting.key: setting for setting in settings}

    current = component_props(session) if props is None else props
    inputs = tuple(_value(ref, settings_by_key, current) for ref in dep.inputs)
    state = tuple(_value(ref, settings_by_key, current) for ref in dep.state)
    changed = tuple(settings_by_key) or ((inputs[0].key,) if inputs else ())

    return session.call_callback(
        CallbackBody(
            output=dep.output,
            inputs=inputs,
            state=state,
            changed_prop_ids=changed,
        )
    )


def apply_set(session: AppSession, spec: str) -> SetResult:
    """Change one input and show exactly what changed.

    `spec` is "id.prop=value". Runs every callback the change triggers and
    reports, per output prop, whether it changed and what it is now.
    """
    (setting,) = parse_set_specs([spec])
    deps = triggered_by(session, setting.id, setting.prop)
    if not deps:
        raise CallbackNotFoundError(f"no callback is triggered by {setting.key}")

    current = component_props(session)
    runnable, blocked = runnable_callbacks(deps)
    changes = [
        change for dep in runnable for change in _changes_for(dep, setting, current, session)
    ]

    return SetResult(
        key=setting.key,
        from_value=_old_value(setting.id, setting.prop, current),
        to_value=setting.value,
        outputs=tuple(changes),
        not_run=blocked,
    )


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
        dep.output: invoke(session, dep.output, settings, props=criteria.props).outputs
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
        for dep in session.dependencies()
        if any(ref.id == id_ and ref.prop == prop for ref in dep.inputs)
    ]


def runnable_callbacks(
    deps: list[CallbackSpec],
) -> tuple[list[CallbackSpec], tuple[str, ...]]:
    """Split callbacks into ones dij can run and ones it cannot (with why)."""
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


def _changes_for(
    dep: CallbackSpec,
    setting: InputSetting,
    current: Mapping[str, JsonObj],
    session: AppSession,
) -> tuple[OutputChange, ...]:
    response = invoke(session, dep.output, (setting,), props=current)
    changes = []
    for out in dep.outputs:
        after = _prop_value(response.outputs, out.id, out.prop)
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


def _prop_value(outputs: JsonObj, id_: str, prop: str) -> JsonValue:
    entry = outputs.get(id_)
    if not isinstance(entry, dict):
        return None
    return entry.get(prop)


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
    return ref.model_copy(update={"value": value})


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
