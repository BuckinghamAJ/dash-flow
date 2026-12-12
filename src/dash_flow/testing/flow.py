"""Immutable pipe-driven flow state and entry points for testing Dash apps."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import NoReturn, Protocol

import dash

from dash_flow.client import (
    AppClient,
    connect_url,
    extract_app_props,
    from_app,
    open_client,
)
from dash_flow.config import Config
from dash_flow.engine import OutputChange, run_initial
from dash_flow.errors import FlowAssertionError, ParseError
from dash_flow.layout import Children, SessionState, extract_props, overlay_tree
from dash_flow.parse import JsonObj, JsonValue, canonical_id, split_prop_path

type Step = Callable[[Flow], Flow]


class DashFlowFactory(Protocol):
    """Callable returned by the `dash_flow` pytest fixture."""

    def __call__(
        self,
        target: dash.Dash | str | AppClient | None = None,
        *,
        url: str | None = None,
        path: str = "/",
        run_initial: bool = True,
    ) -> Flow: ...


@dataclass(frozen=True, slots=True)
class StepRecord:
    """One completed step in a flow's execution trace."""

    description: str
    summary: str


@dataclass(frozen=True, slots=True)
class Flow:
    """Immutable state snapshot of a Dash workflow test.

    Piping (`flow | step`) produces a new `Flow` without mutating prior ones,
    so tests can branch freely from shared intermediate states.
    """

    base_client: AppClient
    state: SessionState = field(default_factory=SessionState)
    path: str = "/"
    page_trees: tuple[Children, ...] = ()
    last_changes: tuple[OutputChange, ...] = ()
    skipped_client_callbacks: tuple[str, ...] = ()
    history: tuple[StepRecord, ...] = ()

    def __or__(self, step: Step) -> Flow:
        return step(self)

    def app_client(self) -> AppClient:
        return self.base_client.with_state(self.state)

    def props(self) -> dict[str, JsonObj]:
        """Current component props on the active page (plus shell), overlaid with state."""
        if self.page_trees:
            return extract_props(overlay_tree(tree, self.state) for tree in self.page_trees)
        return extract_app_props(self.app_client(), path=self.path)

    def resolve(self, prop_path: str) -> tuple[bool, JsonValue]:
        """Resolve `"id.prop"` or nested `"id.prop.key.0"` against current page props."""
        component_id, prop, rest = split_prop_path(prop_path)
        comp = self.props().get(component_id)
        if comp is None:
            return False, None
        if prop not in comp:
            if prop == "n_clicks" and not rest:
                return True, 0
            return False, None
        return _walk_path(comp[prop], list(rest))

    def get(self, prop_path: str) -> JsonValue:
        """Read `"id.prop"` or nested `"id.prop.key.0"`, returning None if missing."""
        return self.resolve(prop_path)[1]

    def has_component(self, component_id: str | Mapping[str, JsonValue]) -> bool:
        """Whether `component_id` is currently mounted on the active page or shell."""
        return canonical_id(component_id) in self.props()

    def record(self, description: str, summary: str) -> Flow:
        """Return a new `Flow` with one trace entry appended."""
        return replace(self, history=(*self.history, StepRecord(description, summary)))

    def fail(self, step_desc: str, detail: str) -> NoReturn:
        """Raise `FlowAssertionError` with step context, diff, and full transition trace."""
        step_num = len(self.history) + 1
        lines = [
            f"FlowAssertionError at step {step_num}: {step_desc}",
            *(f"  {line}" for line in detail.splitlines()),
            f"  Page: {self.path}",
            "  Trace:",
            *(
                f"    {idx}. {entry.description} -> {entry.summary}"
                for idx, entry in enumerate(self.history, start=1)
            ),
            f"    {step_num}. {step_desc} -> FAILED",
        ]
        raise FlowAssertionError("\n".join(lines))


def _walk_path(value: JsonValue, segments: list[str]) -> tuple[bool, JsonValue]:
    current: JsonValue = value
    for seg in segments:
        if isinstance(current, dict) and seg in current:
            current = current[seg]
        elif isinstance(current, list) and seg.isdigit() and int(seg) < len(current):
            current = current[int(seg)]
        else:
            return False, None
    return True, current


def short_repr(value: JsonValue, *, limit: int = 60) -> str:
    """Compact repr for trace summaries."""
    text = repr(value)
    return text if len(text) <= limit else f"{text[: limit - 3]}..."


def summarize_changes(changes: tuple[OutputChange, ...]) -> str:
    """One-line summary of callback outputs for step traces."""
    if not changes:
        return "ok"
    return ", ".join(f"{c.id}.{c.prop}={short_repr(c.after)}" for c in changes)


def load_page(current: Flow, *, description: str, run_callbacks: bool) -> Flow:
    """Load `current.path` and optionally run `prevent_initial_call=False` callbacks."""
    base = current.base_client
    page_tree = base.page_layout(current.path)
    trees: tuple[Children, ...] = (
        (page_tree, base.shell_layout(current.path)) if base.is_multi_page() else (page_tree,)
    )
    initial_props = extract_props(overlay_tree(tree, current.state) for tree in trees)
    changes, skipped = (
        run_initial(current.app_client(), path=current.path, page_props=initial_props)
        if run_callbacks
        else ((), ())
    )
    next_state = (
        current.state.with_updates((c.id, c.prop, c.after) for c in changes)
        if changes
        else current.state
    )
    return replace(
        current,
        state=next_state,
        page_trees=trees,
        last_changes=changes,
        skipped_client_callbacks=skipped,
        history=(*current.history, StepRecord(description, summarize_changes(changes))),
    )


def flow(
    target: dash.Dash | str | AppClient | None = None,
    *,
    url: str | None = None,
    path: str = "/",
    run_initial: bool = True,
) -> Flow:
    """Start an immutable test `Flow` for an in-process Dash app, target, client, or URL."""
    cfg = Config.load()
    if url is not None:
        if target is not None:
            raise ParseError("pass either target or url to flow, not both")
        base = connect_url(url, max_cascade_steps=cfg.max_cascade_steps)
        label = f"url={url!r}"
    elif target is None:
        if cfg.url is not None:
            base = connect_url(cfg.url, max_cascade_steps=cfg.max_cascade_steps)
            label = f"url={cfg.url!r}"
        elif cfg.app is not None:
            base = open_client(cfg.app, max_cascade_steps=cfg.max_cascade_steps)
            label = repr(cfg.app)
        else:
            raise ParseError(
                "flow requires an app, module target, AppClient, url=, or configured app/url"
            )
    elif isinstance(target, dash.Dash):
        base = from_app(target, max_cascade_steps=cfg.max_cascade_steps)
        label = repr(target.title or target.config.name)
    elif isinstance(target, str):
        base = open_client(target, max_cascade_steps=cfg.max_cascade_steps)
        label = repr(target)
    else:
        base, label = target, "client"
    return load_page(
        Flow(base_client=base, path=path),
        description=f"flow({label}, path={path!r})",
        run_callbacks=run_initial,
    )
