"""Health checks: is the app put together correctly?"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import chain

from dash_flow.client import AppClient
from dash_flow.errors import DashFlowError
from dash_flow.layout import Children, extract_props, iter_identified_nodes
from dash_flow.parse import ComponentIdLike, JsonObj, canonical_id, has_wildcard
from dash_flow.types import Callback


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


def run_checks(client: AppClient) -> tuple[Check, ...]:
    """Run all structural health checks against `client`."""
    pages = _load_pages(client)
    callbacks = client.callbacks()
    trees = [*pages.loaded.values(), client.shell_layout()]
    ids = _tree_ids(trees)
    page_props = extract_props(trees)
    return (
        _check_layout(client),
        _check_pages(pages),
        _check_references(callbacks, ids),
        _check_duplicates(pages),
        _check_input_values(callbacks, page_props),
        _check_runnable(callbacks),
    )


def has_failures(checks: Sequence[Check], *, strict: bool = False) -> bool:
    """Return True if any check failed (or warned when `strict=True`)."""
    failing = {CheckStatus.FAIL, CheckStatus.WARN} if strict else {CheckStatus.FAIL}
    return any(check.status in failing for check in checks)


def _load_pages(client: AppClient) -> PageLayouts:
    loaded: dict[str, Children] = {}
    failed: dict[str, str] = {}
    for page in client.pages():
        try:
            loaded[page.path] = client.page_layout(page.path)
        except DashFlowError as error:
            failed[page.path] = str(error)
    return PageLayouts(loaded=loaded, failed=failed)


def _check_layout(client: AppClient) -> Check:
    if client.app is None:
        return Check(CheckStatus.WARN, "cannot check the app module over HTTP")
    has_layout = client.app.layout is not None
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
    return frozenset(cid for tree in trees for cid, _ in iter_identified_nodes(tree))


def _check_references(callbacks: Sequence[Callback], ids: frozenset[str]) -> Check:
    """Every id a callback reads or writes must exist on some page."""
    missing = [
        f"{ref.id} (input of {cb.output})"
        for cb in callbacks
        for ref in chain(cb.inputs, cb.state)
        if _is_concrete_user_id(ref.id) and canonical_id(ref.id) not in ids
    ] + [
        f"{out.id} (output of {cb.output})"
        for cb in callbacks
        for out in cb.outputs
        if _is_concrete_user_id(out.id) and canonical_id(out.id) not in ids
    ]
    if missing:
        return Check(
            CheckStatus.FAIL,
            "callback references to components that do not exist: " + ", ".join(missing),
        )
    return Check(CheckStatus.OK, "every callback input/output id exists on a page")


def _is_concrete_user_id(id_: ComponentIdLike) -> bool:
    """Exclude Dash's `_pages_*` internals and wildcard templates."""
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
    for cid, _ in iter_identified_nodes(tree):
        if cid in seen:
            dupes.add(cid)
        seen.add(cid)
    return frozenset(dupes)


def _check_input_values(callbacks: Sequence[Callback], page_props: Mapping[str, JsonObj]) -> Check:
    """Inputs should have a knowable starting value in the layout."""
    unclear = sorted(
        f"{canonical_id(ref.id)}.{ref.prop}"
        for cb in callbacks
        for ref in cb.inputs
        if _is_concrete_user_id(ref.id)
        and ref.prop != "n_clicks"
        and ref.prop not in page_props.get(canonical_id(ref.id), {})
    )
    if unclear:
        return Check(
            CheckStatus.WARN,
            "input props with no starting value in the layout: " + ", ".join(unclear),
        )
    return Check(CheckStatus.OK, "every input has a knowable starting value")


def _check_runnable(callbacks: Sequence[Callback]) -> Check:
    clientside = [cb.output for cb in callbacks if cb.clientside]
    if clientside:
        return Check(
            CheckStatus.WARN,
            "clientside callbacks cannot be run by dash-flow: " + ", ".join(clientside),
        )
    return Check(CheckStatus.OK, "no clientside callbacks")
