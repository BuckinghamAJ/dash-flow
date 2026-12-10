"""Immutable pipe-driven flow state and entry points for testing Dash apps."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import NoReturn, Protocol

import dash

from dash_flow.config import Config
from dash_flow.errors import FlowAssertionError, ParseError
from dash_flow.invoke import OutputChange, run_initial_callbacks
from dash_flow.layout import component_props, props_from_trees
from dash_flow.load import AppSession, attach, from_app, session
from dash_flow.models import Children, JsonObj, JsonValue
from dash_flow.state import SessionState, StatefulAppSession, overlay_tree

type Step = Callable[[Flow], Flow]
_FLAT_PROP_TYPES = (str, int, float, bool, type(None))


class DashFlowFactory(Protocol):
    """Callable returned by the `dash_flow` pytest fixture."""

    def __call__(
        self,
        target: dash.Dash | str | AppSession | None = None,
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

    base_session: AppSession
    state: SessionState = field(default_factory=SessionState)
    path: str = "/"
    page_trees: tuple[Children, ...] = ()
    last_changes: tuple[OutputChange, ...] = ()
    last_not_run: tuple[str, ...] = ()
    history: tuple[StepRecord, ...] = ()
    _props_cache: dict[str, JsonObj] | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def __or__(self, step: Step) -> Flow:
        return step(self)

    def app_session(self) -> AppSession:
        return StatefulAppSession(
            client=self.base_session.client,
            app=self.base_session.app,
            state=self.state,
            base=self.base_session,
        )

    def cached_props(self) -> Mapping[str, JsonObj]:
        """Current component props on the active page (plus shell), cached per Flow."""
        if self._props_cache is not None:
            return self._props_cache
        if self.page_trees:
            props = props_from_trees(overlay_tree(tree, self.state) for tree in self.page_trees)
        else:
            props = component_props(self.app_session(), path=self.path)
        # Internal cache on frozen Flow; state and page_trees are immutable per instance.
        object.__setattr__(self, "_props_cache", props)
        return props

    def with_cached_props(self, props: dict[str, JsonObj]) -> Flow:
        """Attach a precomputed props snapshot to this Flow (internal optimization)."""
        object.__setattr__(self, "_props_cache", props)
        return self

    def inherit_props_cache(self, source: Flow) -> Flow:
        """Carry over an already-computed props cache from `source` when props are unchanged."""
        if source._props_cache is not None:
            object.__setattr__(self, "_props_cache", source._props_cache)
        return self

    def props(self) -> dict[str, JsonObj]:
        """Current component props on the active page (plus shell), overlaid with state."""
        return dict(self.cached_props())

    def resolve(self, target: str) -> tuple[bool, JsonValue]:
        """Resolve `"id.prop"` or nested `"id.prop.key.0"` against current page props."""
        parts = target.split(".")
        if len(parts) < 2 or not parts[0] or not parts[1]:
            raise ParseError(f"target must be 'id.prop' or 'id.prop.path', got {target!r}")
        id_, prop, *rest = parts
        comp = self.cached_props().get(id_)
        if comp is None:
            return False, None
        if prop not in comp:
            if prop == "n_clicks" and not rest:
                return True, 0
            return False, None
        return _walk_path(comp[prop], rest)

    def get(self, target: str) -> JsonValue:
        """Read `"id.prop"` or nested `"id.prop.key.0"`, returning None if missing."""
        return self.resolve(target)[1]

    def has_component(self, component_id: str) -> bool:
        """Whether `component_id` is currently mounted on the active page or shell."""
        return component_id in self.cached_props()

    def record(self, description: str, summary: str) -> Flow:
        """Return a new Flow with one trace entry appended."""
        next_flow = replace(self, history=(*self.history, StepRecord(description, summary)))
        return next_flow.inherit_props_cache(self)

    def fail(self, step_desc: str, detail: str) -> NoReturn:
        """Raise FlowAssertionError with step context, diff, and full transition trace."""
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


def apply_prop_updates_if_flat(
    prev_props: Mapping[str, JsonObj],
    updates: Iterable[tuple[str, str, JsonValue]],
) -> dict[str, JsonObj] | None:
    """Incrementally update a props map when no update mounts/unmounts child components."""
    next_props: dict[str, JsonObj] | None = None
    for id_, prop, value in updates:
        if prop == "children":
            if not isinstance(value, _FLAT_PROP_TYPES):
                return None
            existing = (next_props or prev_props).get(id_)
            if existing is not None and not isinstance(existing.get("children"), _FLAT_PROP_TYPES):
                return None
        if next_props is None:
            next_props = dict(prev_props)
        next_props[id_] = {**next_props.get(id_, {}), prop: value}
    return next_props if next_props is not None else dict(prev_props)


def apply_initial(current: Flow, *, description: str, run_initial: bool) -> Flow:
    """Load `current.path` and optionally run `prevent_initial_call=False` callbacks."""
    base = current.base_session
    page_tree = base.page_layout(current.path)
    trees: tuple[Children, ...] = (
        (page_tree, base.raw_layout(current.path)) if base.is_multi_page() else (page_tree,)
    )
    initial_props = props_from_trees(overlay_tree(tree, current.state) for tree in trees)
    changes, blocked = (
        run_initial_callbacks(current.app_session(), path=current.path, props=initial_props)
        if run_initial
        else ((), ())
    )
    next_state = (
        current.state.with_updates((c.id, c.prop, c.after) for c in changes)
        if changes
        else current.state
    )
    next_flow = replace(
        current,
        state=next_state,
        page_trees=trees,
        last_changes=changes,
        last_not_run=blocked,
        history=(*current.history, StepRecord(description, summarize_changes(changes))),
    )
    if not changes:
        return next_flow.with_cached_props(initial_props)
    updated_props = apply_prop_updates_if_flat(
        initial_props, ((c.id, c.prop, c.after) for c in changes)
    )
    if updated_props is not None:
        return next_flow.with_cached_props(updated_props)
    return next_flow


def flow(
    target: dash.Dash | str | AppSession | None = None,
    *,
    url: str | None = None,
    path: str = "/",
    run_initial: bool = True,
) -> Flow:
    """Start an immutable test Flow for an in-process Dash app, spec, session, or URL."""
    if url is not None:
        if target is not None:
            raise ParseError("pass either target or url to flow, not both")
        base, label = attach(url), f"url={url!r}"
    elif target is None:
        cfg = Config.load()
        if cfg.url is not None:
            base, label = attach(cfg.url), f"url={cfg.url!r}"
        elif cfg.app is not None:
            base, label = session(cfg.app), repr(cfg.app)
        else:
            raise ParseError(
                "flow requires an app, module spec, AppSession, url=, or configured app/url"
            )
    elif isinstance(target, dash.Dash):
        base, label = from_app(target), repr(target.title or target.config.name)
    elif isinstance(target, str):
        base, label = session(target), repr(target)
    else:
        base, label = target, "session"
    return apply_initial(
        Flow(base_session=base, path=path),
        description=f"flow({label}, path={path!r})",
        run_initial=run_initial,
    )
