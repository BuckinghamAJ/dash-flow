"""Run one callback headlessly and return its output as JSON.

Builds the `/_dash-update-component` request body correctly (single or
multi-output), fills input values from the app's current layout unless you
override them with `set_values`.
"""

from __future__ import annotations

import json
from typing import Any

from . import layout as L
from .load import AppSession, parse_output


def invoke(
    session: AppSession,
    output: str,
    set_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the callback whose output id contains `output`, return its response.

    `set_values` maps {"id.prop": value} for the inputs you want to change.
    """
    dep = session.find_callback(output)
    if dep.get("clientside_function"):
        raise RuntimeError(f"cannot run clientside callback {dep['output']!r}")
    if any(not isinstance(i["id"], str) for i in _flatten(dep["inputs"])):
        raise RuntimeError(
            f"cannot run pattern-matching callback {dep['output']!r} (v1 limitation)"
        )

    set_values = set_values or {}
    current = L.component_props(session)

    inputs = [_value(i, set_values, current) for i in _flatten(dep["inputs"])]
    state = [_value(i, set_values, current) for i in _flatten(dep["state"])]

    changed = list(set_values)
    if not changed and inputs:
        first = inputs[0]
        changed = [f"{first['id']}.{first['property']}"]

    resp = session.call_callback(dep["output"], inputs=inputs, state=state, changed=changed)
    return resp.get("response", resp)


def _flatten(ids: Any) -> list[dict[str, Any]]:
    if not ids:
        return []
    out = []
    for item in ids:
        if isinstance(item, list):
            out.extend(x for x in item if isinstance(x, dict))
        elif isinstance(item, dict):
            out.append(item)
    return out


def _value(
    item: dict[str, Any],
    set_values: dict[str, Any],
    current: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """One input/state dict with its `value` filled in."""
    key = f"{item['id']}.{item['property']}"
    if key in set_values:
        value = set_values[key]
    else:
        props = current.get(item["id"], {})
        value = props.get(item["property"])
        if value is None and item["property"] == "n_clicks":
            value = 0
    return {"id": item["id"], "property": item["property"], "value": value}


def triggered_by(session: AppSession, id_: str, prop: str) -> list[dict[str, Any]]:
    """Every callback that fires when `id.prop` changes."""
    deps = session.dependencies()
    return [
        d
        for d in deps
        if any(
            isinstance(i.get("id"), str) and i["id"] == id_ and i["property"] == prop
            for i in _flatten(d["inputs"])
        )
    ]


def _runnable(deps: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Split callbacks into ones dij can run and ones it cannot (with why)."""
    ok, blocked = [], []
    for dep in deps:
        if dep.get("clientside_function"):
            blocked.append(f"{dep['output']}: clientside")
        elif any(not isinstance(i["id"], str) for i in _flatten(dep["inputs"])):
            blocked.append(f"{dep['output']}: pattern matching")
        else:
            ok.append(dep)
    return ok, blocked


def _options_for(id_: str, prop: str, current: dict[str, dict[str, Any]]) -> list[Any]:
    """Allowed values for an input, from its options/values prop."""
    props = current.get(id_, {})
    raw = props.get("options", props.get("values")) if prop == "value" else props.get(prop)
    if not isinstance(raw, list) or not raw:
        raise RuntimeError(f"no options known for {id_}.{prop}")
    values = [v.get("value", v.get("label")) if isinstance(v, dict) else v for v in raw]
    if any(v is None for v in values):
        raise RuntimeError(f"could not read options for {id_}.{prop}")
    return values


def _old_value(id_: str, prop: str, current: dict[str, dict[str, Any]]) -> Any:
    value = current.get(id_, {}).get(prop)
    if value is None and prop == "n_clicks":
        return 0
    return value


def _scalar(value: Any) -> bool:
    return isinstance(value, (str, int, float, bool))


def apply_set(session: AppSession, spec: str) -> dict[str, Any]:
    """Change one input and show exactly what changed.

    `spec` is "id.prop=value". Runs every callback the change triggers and
    reports, per output prop, whether it changed and what it is now.
    """
    key, sep, raw = spec.partition("=")
    if not sep or "." not in key:
        raise RuntimeError(f"set expects id.prop=value, got {spec!r}")
    id_, _, prop = key.rpartition(".")
    value = parse_set_value(raw)
    set_values = {f"{id_}.{prop}": value}

    current = L.component_props(session)
    deps = triggered_by(session, id_, prop)
    if not deps:
        raise RuntimeError(f"no callback is triggered by {id_}.{prop}")
    runnable, blocked = _runnable(deps)

    outputs = []
    for dep in runnable:
        resp = invoke(session, dep["output"], set_values)
        for out in parse_output(dep["output"]):
            after = resp.get(out["id"], {}).get(out["property"])
            before = _old_value(out["id"], out["property"], current)
            entry: dict[str, Any] = {
                "output": dep["output"],
                "id": out["id"],
                "prop": out["property"],
                "changed": before != after,
                "after": after,
            }
            if _scalar(before):
                entry["before"] = before
            outputs.append(entry)

    return {
        "changed": {
            f"{id_}.{prop}": {
                "from": _old_value(id_, prop, current),
                "to": value,
            }
        },
        "outputs": outputs,
        "not_run": blocked,
    }


def explore(session: AppSession, spec: str) -> list[dict[str, Any]]:
    """Try every option of one input and collect the outputs.

    `spec` is "id.prop", e.g. "data-dropdown.value". Runs every callback the
    input triggers, once per option.
    """
    if "." not in spec:
        raise RuntimeError(f"explore expects id.prop, got {spec!r}")
    id_, _, prop = spec.rpartition(".")

    current = L.component_props(session)
    options = _options_for(id_, prop, current)
    deps = triggered_by(session, id_, prop)
    if not deps:
        raise RuntimeError(f"no callback is triggered by {id_}.{prop}")
    runnable, blocked = _runnable(deps)

    results = []
    for option in options:
        set_values = {f"{id_}.{prop}": option}
        responses: dict[str, Any] = {}
        for dep in runnable:
            responses[dep["output"]] = invoke(session, dep["output"], set_values)
        results.append(
            {
                "set": {f"{id_}.{prop}": option},
                "outputs": responses,
                "not_run": blocked,
            }
        )
    return results


def parse_set_value(raw: str) -> Any:
    """'3' -> 3, 'true' -> True, '[1,2]' -> [1, 2], else the raw string."""
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return raw


def parse_set_specs(specs: list[str]) -> dict[str, Any]:
    """['data-dropdown.value=margin'] -> {'data-dropdown.value': 'margin'}"""
    out: dict[str, Any] = {}
    for spec in specs:
        key, sep, raw = spec.partition("=")
        if not sep:
            raise RuntimeError(f"--set expects id.prop=value, got {spec!r}")
        out[key.strip()] = parse_set_value(raw)
    return out
