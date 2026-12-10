"""Pytest plugin providing the `dash_flow` fixture."""

from __future__ import annotations

import pytest

from dash_flow.testing.flow import DashFlowFactory, flow


@pytest.fixture
def dash_flow() -> DashFlowFactory:
    """Return a factory that starts an immutable `Flow` for testing a Dash app.

    Call with one target (either positional `target` or keyword `url`):
        - `dash_flow(app)` — in-process `dash.Dash` instance
        - `dash_flow("pkg.module:app")` — module spec (or `"path/to/app.py:app"`)
        - `dash_flow(app_session)` — existing `AppSession`
        - `dash_flow(url="http://localhost:8050")` — running Dash server over HTTP

    Options:
        - `path="/"` — initial page path to load
        - `run_initial=True` — run `prevent_initial_call=False` callbacks on mount

    Pipe steps from `dash_flow.testing` with `|`:
        Actions: `goto`, `set_prop`, `click`, `reset` (or any `Flow -> Flow` fn)
        Asserts: `expect`, `expect_changed`, `expect_unchanged`,
                 `expect_present`, `expect_absent`, `matches`, `check`

    Example:
        from dash_flow.testing import click, expect, goto

        def test_counter(dash_flow):
            base = dash_flow("examples.app:app") | goto("/counter") | click("counter-btn")
            base | click("counter-btn") | expect("counter-output.children", "Clicks: 2")
            base | expect("counter-output.children", "Clicks: 1")  # immutable branching
    """
    return flow
