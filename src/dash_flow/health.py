"""Health checks: is the app put together correctly?

Each check reports ok/warn/fail with a plain message. Any fail means the
CLI exits 1, so an agent can treat `dash-flow health` as a gate.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from itertools import chain

from dash_flow.errors import DashFlowError
from dash_flow.load import AppSession
from dash_flow.models import CallbackSpec, Children, JsonObj, iter_nodes
from dash_flow.pattern import ComponentIdLike, canonical_id, has_wildcard


class CheckStatus(StrEnum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True, slots=True)
class Check:
    status: CheckStatus
    message: str

    def to_json(self) -> JsonObj:
        return {"status": self.status.value, "message": self.message}


@dataclass(frozen=True, slots=True)
class PageLayouts:
    """What each registered page did when `dash-flow` tried to load it."""

    loaded: dict[str, Children]
    failed: dict[str, str]

    @property
    def paths(self) -> list[str]:
        return list(self.loaded) + list(self.failed)


def run_checks(session: AppSession) -> tuple[Check, ...]:
    pages = _load_pages(session)
    deps = session.dependencies()
    trees = [*pages.loaded.values(), session.raw_layout()]
    ids = _tree_ids(trees)
    props = _props_from_trees(trees)
    return (
        _check_layout(session),
        _check_pages(pages),
        _check_references(deps, ids),
        _check_duplicates(pages),
        _check_input_values(deps, props),
        _check_runnable(deps),
    )


def has_failures(checks: tuple[Check, ...] | list[Check], *, strict: bool = False) -> bool:
    failing = {CheckStatus.FAIL, CheckStatus.WARN} if strict else {CheckStatus.FAIL}
    return any(check.status in failing for check in checks)


def _load_pages(session: AppSession) -> PageLayouts:
    """Try to load every registered page, keeping failures as data."""
    loaded: dict[str, Children] = {}
    failed: dict[str, str] = {}
    for page in session.pages():
        try:
            loaded[page.path] = session.page_layout(page.path)
        except DashFlowError as error:
            failed[page.path] = str(error)
    return PageLayouts(loaded=loaded, failed=failed)


def _check_layout(session: AppSession) -> Check:
    if session.app is None:
        return Check(CheckStatus.WARN, "cannot check the app module over HTTP")
    has_layout = session.app.layout is not None
    status = CheckStatus.OK if has_layout else CheckStatus.FAIL
    return Check(status, "app imports and has a layout")


def _check_pages(pages: PageLayouts) -> Check:
    if not pages.paths:
        return Check(CheckStatus.WARN, "no pages registered (single-page app)")
    if pages.failed:
        detail = "; ".join(f"{path}: {error}" for path, error in pages.failed.items())
        return Check(CheckStatus.FAIL, f"pages that fail to load: {detail}")
    return Check(CheckStatus.OK, f"{len(pages.loaded)} pages load: {', '.join(pages.loaded)}")


def _tree_ids(trees: Iterable[Children]) -> frozenset[str]:
    """Every component id present in the loaded trees."""
    return frozenset(
        canonical_id(node.id) for tree in trees for node in iter_nodes(tree) if node.id is not None
    )


def _props_from_trees(trees: Iterable[Children]) -> dict[str, JsonObj]:
    """id -> props for every component across the already-loaded trees."""
    props_by_id: dict[str, JsonObj] = {}
    for tree in trees:
        for node in iter_nodes(tree):
            if node.id is None:
                continue
            cid = canonical_id(node.id)
            if cid not in props_by_id:
                props_by_id[cid] = node.props
    return props_by_id


def _check_references(deps: list[CallbackSpec], ids: frozenset[str]) -> Check:
    """Every id a callback reads or writes must exist on some page."""
    missing = [
        f"{ref.id} (input of {dep.output})"
        for dep in deps
        for ref in chain(dep.inputs, dep.state)
        if _is_external(ref.id) and canonical_id(ref.id) not in ids
    ] + [
        f"{out.id} (output of {dep.output})"
        for dep in deps
        for out in dep.outputs
        if _is_external(out.id) and canonical_id(out.id) not in ids
    ]
    if missing:
        return Check(
            CheckStatus.FAIL,
            "callback references to components that do not exist: " + ", ".join(missing),
        )
    return Check(CheckStatus.OK, "every callback input/output id exists on a page")


def _is_external(id_: ComponentIdLike) -> bool:
    """Exclude Dash's `_pages_*` internals and runtime-matched wildcard templates."""
    if has_wildcard(id_):
        return False
    return not canonical_id(id_).startswith("_pages_")


def _check_duplicates(pages: PageLayouts) -> Check:
    dupes = [
        f"{path}: {', '.join(sorted(ids))}"
        for path, tree in pages.loaded.items()
        if (ids := _duplicate_ids(tree))
    ]
    if dupes:
        return Check(CheckStatus.FAIL, "duplicate component ids: " + "; ".join(dupes))
    return Check(CheckStatus.OK, "no duplicate ids on a page")


def _duplicate_ids(tree: Children) -> frozenset[str]:
    seen: set[str] = set()
    dupes: set[str] = set()
    for node in iter_nodes(tree):
        if node.id is None:
            continue
        cid = canonical_id(node.id)
        if cid in seen:
            dupes.add(cid)
        seen.add(cid)
    return frozenset(dupes)


def _check_input_values(deps: list[CallbackSpec], props: Mapping[str, JsonObj]) -> Check:
    """Inputs should have a knowable starting value in the layout."""
    unclear = sorted(
        f"{canonical_id(ref.id)}.{ref.prop}"
        for dep in deps
        for ref in dep.inputs
        if _is_external(ref.id)
        and ref.prop != "n_clicks"
        and ref.prop not in props.get(canonical_id(ref.id), {})
    )
    if unclear:
        return Check(
            CheckStatus.WARN,
            "input props with no starting value in the layout: " + ", ".join(unclear),
        )
    return Check(CheckStatus.OK, "every input has a knowable starting value")


def _check_runnable(deps: list[CallbackSpec]) -> Check:
    clientside = [dep.output for dep in deps if dep.clientside]
    if clientside:
        return Check(
            CheckStatus.WARN,
            "clientside callbacks cannot be run by dash-flow: " + ", ".join(clientside),
        )
    return Check(CheckStatus.OK, "no clientside callbacks")
