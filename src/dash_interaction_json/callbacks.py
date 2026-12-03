"""Turn the dependencies list into a simple callback graph.

For each callback you get what goes in, what comes out, which values each
input can take (from its `options`/`values` prop), and flags for anything
`dij` cannot run (clientside, pattern matching).
"""

from __future__ import annotations

from typing import Any

from .layout import component_props
from .load import AppSession


def callback_map(session: AppSession) -> list[dict[str, Any]]:
    deps = session.dependencies()
    props_by_id = component_props(session)

    out = []
    for dep in deps:
        inputs = _flatten(dep["inputs"])
        state = _flatten(dep["state"])
        entry: dict[str, Any] = {
            "output": dep["output"],
            "inputs": [{"id": i["id"], "prop": i["property"]} for i in inputs],
            "state": [{"id": i["id"], "prop": i["property"]} for i in state],
        }
        values = _input_values(inputs + state, props_by_id)
        if values:
            entry["input_values"] = values
        clientside = dep.get("clientside_function") is not None
        pattern = any(not isinstance(i["id"], str) for i in inputs + state)
        if clientside or pattern:
            entry["notes"] = [
                *(["clientside: cannot be run by dij"] if clientside else []),
                *(["pattern matching: cannot be run by dij"] if pattern else []),
            ]
        entry["clientside"] = clientside
        out.append(entry)
    return out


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


def _input_values(
    items: list[dict[str, Any]], props_by_id: dict[str, dict[str, Any]]
) -> dict[str, list[Any]]:
    """{"id.prop": [allowed values]} from options/values props."""
    values: dict[str, list[Any]] = {}
    for item in items:
        key = f"{item['id']}.{item['property']}"
        props = props_by_id.get(item["id"], {})
        options = props.get(item["property"])
        if item["property"] == "value":
            options = props.get("options", props.get("values"))
        if isinstance(options, list) and options:
            simple = [v.get("value", v.get("label")) if isinstance(v, dict) else v for v in options]
            if all(v is not None for v in simple):
                values[key] = simple
    return values
