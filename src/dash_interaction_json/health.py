"""Health checks: is the app put together correctly?

Each check reports ok/warn/fail with a plain message. Any fail means the
CLI exits 1, so an agent can treat `dij health` as a gate.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import layout as L
from .load import AppSession

OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass
class Check:
    status: str
    message: str


def run_checks(session: AppSession) -> list[Check]:
    checks: list[Check] = []

    # 1. the app has a layout
    has_layout = session.app.layout is not None
    checks.append(Check(OK if has_layout else FAIL, "app imports and has a layout"))

    # 2. every registered page loads
    pages = [p["path"] for p in session.pages()]
    page_layouts: dict[str, Any] = {}
    errors: list[str] = []
    for path in pages:
        try:
            page_layouts[path] = session.page_layout(path)
        except RuntimeError as e:
            errors.append(f"{path}: {e}")
    if not pages:
        checks.append(Check(WARN, "no pages registered (single-page app)"))
    elif errors:
        checks.append(Check(FAIL, "pages that fail to load: " + "; ".join(errors)))
    else:
        checks.append(Check(OK, f"{len(pages)} pages load: {', '.join(pages)}"))

    deps = session.dependencies()

    # 3. every callback input/state/output id exists on a page
    page_ids: set[str] = set()
    for layout_ in list(page_layouts.values()) + ([session.raw_layout()] if not pages else []):
        _collect_ids(layout_, page_ids)
    missing = []
    for dep in deps:
        for item in _flatten(dep["inputs"] + dep["state"]):
            if not isinstance(item["id"], str) or item["id"].startswith("_pages_"):
                continue
            if item["id"] not in page_ids:
                missing.append(f"{item['id']} (input of {dep['output']})")
        for out in L.parse_output(dep["output"]):
            if out["id"] not in page_ids and not out["id"].startswith("_pages_"):
                missing.append(f"{out['id']} (output of {dep['output']})")
    if missing:
        checks.append(
            Check(
                FAIL,
                "callback references to components that do not exist: " + ", ".join(missing),
            )
        )
    else:
        checks.append(Check(OK, "every callback input/output id exists on a page"))

    # 4. no duplicate ids within a page
    dupes = []
    for path, layout_ in page_layouts.items():
        seen: set[str] = set()
        dup: set[str] = set()
        ids: set[str] = set()
        _collect_ids(layout_, ids, seen, dup)
        if dup:
            dupes.append(f"{path}: {', '.join(sorted(dup))}")
    if dupes:
        checks.append(Check(FAIL, "duplicate component ids: " + "; ".join(dupes)))
    else:
        checks.append(Check(OK, "no duplicate ids on a page"))

    # 5. inputs have a knowable starting value
    props = L.component_props(session)
    unclear = []
    for dep in deps:
        for item in _flatten(dep["inputs"]):
            if (
                not isinstance(item["id"], str)
                or item["id"].startswith("_pages_")
                or item["property"] == "n_clicks"
            ):
                continue
            if item["property"] not in props.get(item["id"], {}):
                unclear.append(f"{item['id']}.{item['property']}")
    if unclear:
        checks.append(
            Check(
                WARN,
                "input props with no starting value in the layout: " + ", ".join(sorted(unclear)),
            )
        )
    else:
        checks.append(Check(OK, "every input has a knowable starting value"))

    # 6. callbacks dij cannot run
    clientside = [d["output"] for d in deps if d.get("clientside_function")]
    if clientside:
        checks.append(
            Check(
                WARN,
                "clientside callbacks cannot be run by dij: " + ", ".join(clientside),
            )
        )
    else:
        checks.append(Check(OK, "no clientside callbacks"))

    return checks


def has_failures(checks: list[Check]) -> bool:
    return any(c.status == FAIL for c in checks)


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


def _collect_ids(
    node: Any,
    out: set[str],
    seen: set[str] | None = None,
    dupes: set[str] | None = None,
) -> None:
    if isinstance(node, list):
        for n in node:
            _collect_ids(n, out, seen, dupes)
        return
    if not L._is_component(node):
        return
    id_ = node.get("props", {}).get("id")
    if isinstance(id_, str):
        out.add(id_)
        if seen is not None:
            if id_ in seen and dupes is not None:
                dupes.add(id_)
            seen.add(id_)
    _collect_ids(node.get("props", {}).get("children"), out, seen, dupes)
