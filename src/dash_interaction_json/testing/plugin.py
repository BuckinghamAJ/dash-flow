"""Pytest plugin providing the `dij_app` fixture."""

from __future__ import annotations

import pytest

from dash_interaction_json.testing.flow import DijAppFactory, flow


@pytest.fixture
def dij_app() -> DijAppFactory:
    """Return a factory that starts an immutable `Flow` for testing a Dash app.

    Call with one target (either positional `target` or keyword `url`):
        - `dij_app(app)` — in-process `dash.Dash` instance
        - `dij_app("pkg.module:app")` — module spec (or `"path/to/app.py:app"`)
        - `dij_app(app_session)` — existing `AppSession`
        - `dij_app(url="http://localhost:8050")` — running Dash server over HTTP

    Options:
        - `path="/"` — initial page path to load
        - `run_initial=True` — run `prevent_initial_call=False` callbacks on mount

    Pipe steps from `dash_interaction_json.testing` with `|`:
        Actions: `goto`, `set_prop`, `click`, `reset` (or any `Flow -> Flow` fn)
        Asserts: `expect`, `expect_changed`, `expect_unchanged`,
                 `expect_present`, `expect_absent`, `matches`, `check`

    Example:
        from dash_interaction_json.testing import click, expect, goto

        def test_counter(dij_app):
            base = dij_app("examples.app:app") | goto("/counter") | click("counter-btn")
            base | click("counter-btn") | expect("counter-output.children", "Clicks: 2")
            base | expect("counter-output.children", "Clicks: 1")  # immutable branching
    """
    return flow
