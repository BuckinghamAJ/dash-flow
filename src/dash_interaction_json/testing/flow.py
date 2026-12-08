"""Immutable pipe-driven flow state and entry points for testing Dash apps."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import NoReturn, Protocol

import dash

from dash_interaction_json.errors import FlowAssertionError, ParseError
from dash_interaction_json.invoke import OutputChange, run_initial_callbacks
from dash_interaction_json.layout import component_props
from dash_interaction_json.load import AppSession, attach, from_app, session
from dash_interaction_json.models import JsonObj, JsonValue
from dash_interaction_json.state import SessionState, StatefulAppSession


class Step(Protocol):
    """One stage in a piped `Flow` test."""

    def describe(self) -> str: ...

    def run(self, current: Flow) -> Flow: ...


class DijAppFactory(Protocol):
    """Callable returned by the `dij_app` pytest fixture."""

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
    last_changes: tuple[OutputChange, ...] = ()
    last_not_run: tuple[str, ...] = ()
    history: tuple[StepRecord, ...] = ()

    def __or__(self, step: Step) -> Flow:
        return step.run(self)

    def app_session(self) -> AppSession:
        return StatefulAppSession(
            client=self.base_session.client,
            app=self.base_session.app,
            state=self.state,
        )

    def props(self) -> dict[str, JsonObj]:
        """Current component props on the active page (plus shell), overlaid with state."""
        return component_props(self.app_session(), path=self.path)

    def resolve(self, target: str) -> tuple[bool, JsonValue]:
        """Resolve `"id.prop"` or nested `"id.prop.key.0"` against current page props."""
        parts = target.split(".")
        if len(parts) < 2 or not parts[0] or not parts[1]:
            raise ParseError(f"target must be 'id.prop' or 'id.prop.path', got {target!r}")
        id_, prop, *rest = parts
        comp = self.props().get(id_)
        if comp is None:
            return False, None
        if prop not in comp:
            if prop == "n_clicks" and not rest:
                return True, 0
            return False, None
        return _walk_path(comp[prop], rest)

    def get(self, target: str) -> JsonValue:
        """Read `"id.prop"` or nested `"id.prop.key.0"`, returning None if missing."""
        _found, value = self.resolve(target)
        return value

    def has_component(self, component_id: str) -> bool:
        """Whether `component_id` is currently mounted on the active page or shell."""
        return component_id in self.props()

    def record(self, description: str, summary: str) -> Flow:
        """Return a new Flow with one trace entry appended."""
        return replace(self, history=(*self.history, StepRecord(description, summary)))

    def fail(self, step_desc: str, detail: str) -> NoReturn:
        """Raise FlowAssertionError with step context, diff, and full transition trace."""
        step_num = len(self.history) + 1
        lines = [
            f"FlowAssertionError at step {step_num}: {step_desc}",
            *(f"  {line}" for line in detail.splitlines()),
            f"  Page: {self.path}",
            "  Trace:",
        ]
        for idx, entry in enumerate(self.history, start=1):
            lines.append(f"    {idx}. {entry.description} -> {entry.summary}")
        lines.append(f"    {step_num}. {step_desc} -> FAILED")
        raise FlowAssertionError("\n".join(lines))


def _walk_path(value: JsonValue, segments: list[str]) -> tuple[bool, JsonValue]:
    current: JsonValue = value
    for seg in segments:
        if isinstance(current, dict) and seg in current:
            current = current[seg]
        elif isinstance(current, list) and seg.isdigit():
            idx = int(seg)
            if idx < len(current):
                current = current[idx]
            else:
                return False, None
        else:
            return False, None
    return True, current


def short_repr(value: JsonValue, *, limit: int = 60) -> str:
    """Compact repr for trace summaries."""
    text = repr(value)
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def summarize_changes(changes: tuple[OutputChange, ...]) -> str:
    """One-line summary of callback outputs for step traces."""
    if not changes:
        return "ok"
    return ", ".join(f"{c.id}.{c.prop}={short_repr(c.after)}" for c in changes)


def apply_initial(current: Flow, *, description: str, run_initial: bool) -> Flow:
    """Load `current.path` and optionally run `prevent_initial_call=False` callbacks."""
    app_sess = current.app_session()
    app_sess.page_layout(current.path)
    if not run_initial:
        return replace(
            current,
            last_changes=(),
            last_not_run=(),
            history=(*current.history, StepRecord(description, "ok")),
        )
    changes, blocked = run_initial_callbacks(app_sess, path=current.path)
    next_state = current.state
    for change in changes:
        next_state = next_state.with_output(change.id, change.prop, change.after)
    return replace(
        current,
        state=next_state,
        last_changes=changes,
        last_not_run=blocked,
        history=(*current.history, StepRecord(description, summarize_changes(changes))),
    )


def flow(
    target: dash.Dash | str | AppSession,
    *,
    path: str = "/",
    run_initial: bool = True,
) -> Flow:
    """Start an immutable test Flow for an in-process Dash app, module spec, or AppSession."""
    if isinstance(target, dash.Dash):
        base = from_app(target)
        label = repr(target.title or target.config.name)
    elif isinstance(target, str):
        base = session(target)
        label = repr(target)
    else:
        base = target
        label = "session"
    initial = Flow(base_session=base, path=path)
    return apply_initial(
        initial, description=f"flow({label}, path={path!r})", run_initial=run_initial
    )


def flow_url(url: str, *, path: str = "/", run_initial: bool = True) -> Flow:
    """Start an immutable test Flow attached to a running Dash HTTP server."""
    initial = Flow(base_session=attach(url), path=path)
    return apply_initial(
        initial,
        description=f"flow_url({url!r}, path={path!r})",
        run_initial=run_initial,
    )
