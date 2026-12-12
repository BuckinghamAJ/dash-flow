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
        - `dash_flow(app_client)` — existing `AppClient`
        - `dash_flow(url="http://localhost:8050")` — running Dash server over HTTP

    Options:
        - `path="/"` — initial page path to load
        - `run_initial=True` — run `prevent_initial_call=False` callbacks on mount

    Pipe steps from `dash_flow.testing` with `|`:
        Actions: `goto`, `set_prop`, `click`, `reset` (or any `Flow -> Flow` fn)
        Asserts: `expect`, `expect_changed`, `expect_unchanged`,
                 `expect_present`, `expect_absent`, `matches`, `check`
    """
    return flow
