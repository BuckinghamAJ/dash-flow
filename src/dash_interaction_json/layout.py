"""Clean up the component tree and mark which components are inputs/outputs.

The raw layout JSON is noisy: styles, class names, deep nesting, namespaces.
This module turns it into small dicts an agent can read at a glance, and
cross-references the callback graph so every component knows what it is wired to.
"""

from __future__ import annotations

from typing import Any

from .load import AppSession, parse_output

# Props that never help an agent understand the app.
SKIP_PROPS = {
    "style",
    "className",
    "class_name",
    "n_clicks_timestamp",
    "disable_n_clicks",
    "key",
    "loading_state",
    "persistence",
    "persistence_type",
    "persisted_props",
}


def _roles(deps: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Map component id -> {"role", "triggers", "updated_by", "updated_props"}."""
    roles: dict[str, dict[str, Any]] = {}

    def touch(id_: str, **kw: Any) -> None:
        info = roles.setdefault(
            id_, {"role": set(), "triggers": [], "updated_by": [], "updated_props": []}
        )
        info["role"].update(kw.pop("role", set()))
        for key, values in kw.items():
            for v in values:
                if v not in info[key]:
                    info[key].append(v)

    for dep in deps:
        out_id = dep["output"]
        for item in _flatten(dep["inputs"]):
            touch(item["id"], role={"input"}, triggers=[out_id])
        for item in _flatten(dep["state"]):
            touch(item["id"], role={"state"}, triggers=[out_id])
        for out in parse_output(out_id):
            touch(
                out["id"],
                role={"output"},
                updated_by=[out_id],
                updated_props=[out["property"]],
            )
    return roles


def _flatten(ids: Any) -> list[dict[str, Any]]:
    """Inputs/states may be plain dicts or lists of dicts (pattern matching)."""
    if not ids:
        return []
    out = []
    for item in ids:
        if isinstance(item, list):
            out.extend(x for x in item if isinstance(x, dict))
        elif isinstance(item, dict):
            out.append(item)
    return out


def _keep(key: str, value: Any) -> bool:
    if key in SKIP_PROPS or value is None:
        return False
    if isinstance(value, (str, int, float, bool)):
        return True
    if isinstance(value, list) and all(isinstance(v, (str, int, float, bool)) for v in value):
        return True
    return False


def _simplify(value: Any) -> Any:
    """Options like [{'label': ..., 'value': 'x'}] become ['x']."""
    if isinstance(value, list) and value and isinstance(value[0], dict):
        vals = [v.get("value", v.get("label")) for v in value if isinstance(v, dict)]
        if all(v is not None for v in vals):
            return vals
    return value


def _id(node: dict[str, Any]) -> Any:
    return node.get("props", {}).get("id")


def _is_component(node: Any) -> bool:
    return isinstance(node, dict) and "type" in node and "namespace" in node


def snapshot(layout: Any, deps: list[dict[str, Any]], fmt: str = "tree") -> Any:
    """Simplified page layout with input/output roles marked.

    fmt="tree": nested, mirrors the page. fmt="flat": one entry per
    component that has an id.
    """
    roles = _roles(deps)
    return _tree(layout, roles) if fmt == "tree" else _flat(layout, roles)


# -- tree format ----------------------------------------------------------


def _tree(node: Any, roles: dict[str, dict[str, Any]]) -> Any:
    if isinstance(node, list):
        return [_tree(n, roles) for n in node]
    if not _is_component(node):
        return node

    props = node.get("props", {})
    out: dict[str, Any] = {"type": node["type"]}
    id_ = _id(node)
    if id_ is not None:
        out["id"] = id_
    children = props.get("children")
    if isinstance(children, str):
        out["text"] = children

    info = roles.get(id_) if isinstance(id_, str) else None
    for key, value in props.items():
        if key in ("children", "id"):
            continue
        if _keep(key, value):
            out[key] = _simplify(value)
    if info:
        if info["role"] & {"input", "state"}:
            out["triggers"] = info["triggers"]
        if "output" in info["role"]:
            out["updated_by"] = info["updated_by"]

    kids = _tree(children, roles)
    if kids and not isinstance(children, str):
        out["children"] = kids
    return out


# -- flat format ----------------------------------------------------------


def _flat(node: Any, roles: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    _flat_walk(node, roles, rows)
    return rows


def _flat_walk(node: Any, roles: dict[str, dict[str, Any]], rows: list[dict[str, Any]]) -> None:
    if isinstance(node, list):
        for n in node:
            _flat_walk(n, roles, rows)
        return
    if not _is_component(node):
        return

    id_ = _id(node)
    if isinstance(id_, str):
        props = node.get("props", {})
        row: dict[str, Any] = {"id": id_, "type": node["type"]}
        info = roles.get(id_)
        row["role"] = _role_name(info)
        for key, value in props.items():
            if key in ("children", "id") or not _keep(key, value):
                continue
            row[key] = _simplify(value)
        if info:
            row["callbacks"] = info["triggers"] + info["updated_by"]
            if "output" in info["role"]:
                row["updated_props"] = info["updated_props"]
        rows.append(row)

    _flat_walk(node.get("props", {}).get("children"), roles, rows)


def _role_name(info: dict[str, Any] | None) -> str:
    if not info:
        return "static"
    if "output" in info["role"]:
        return "output" if len(info["role"]) == 1 else "input,output"
    if "input" in info["role"]:
        return "input"
    return "state"


# -- filling in starting values -------------------------------------------


def component_props(session: AppSession) -> dict[str, dict[str, Any]]:
    """id -> props for every component on every page (first page wins)."""
    props_by_id: dict[str, dict[str, Any]] = {}
    for page in session.pages():
        try:
            page_layout = session.page_layout(page["path"])
        except RuntimeError:
            continue
        _collect(page_layout, props_by_id)
    return props_by_id


def _collect(node: Any, out: dict[str, dict[str, Any]]) -> None:
    if isinstance(node, list):
        for n in node:
            _collect(n, out)
        return
    if not _is_component(node):
        return
    props = node.get("props", {})
    id_ = props.get("id")
    if isinstance(id_, str) and id_ not in out:
        out[id_] = {k: v for k, v in props.items() if k != "children"}
    _collect(props.get("children"), out)


def fill_defaults(page_layout: Any, session: AppSession) -> Any:
    """Make sure every prop a callback reads has a visible starting value.

    `n_clicks`-style props start at 0; anything else not set in the layout
    shows as null instead of silently missing.
    """
    deps = session.dependencies()
    wanted: dict[str, set[str]] = {}
    for dep in deps:
        for item in _flatten(dep["inputs"] + dep["state"]):
            id_ = item["id"]
            if isinstance(id_, str):
                wanted.setdefault(id_, set()).add(item["property"])

    if not wanted:
        return page_layout

    def fill(node: Any) -> Any:
        if isinstance(node, list):
            return [fill(n) for n in node]
        if not _is_component(node):
            return node
        props = node.setdefault("props", {})
        id_ = props.get("id")
        if isinstance(id_, str) and id_ in wanted:
            for prop in wanted[id_]:
                if prop not in props:
                    props[prop] = 0 if prop == "n_clicks" else None
        children = props.get("children")
        if isinstance(children, list) or _is_component(children):
            fill(children)
        return node

    return fill(page_layout)
