"""Tests for the pure-Python pipe testing DSL and `dash_flow` pytest fixture."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from textwrap import dedent

import dash
import pytest
from dash import Input, Output, State, dcc, html, no_update
from dash.exceptions import PreventUpdate
from werkzeug.serving import make_server

from dash_flow.errors import CallbackNotFoundError, FlowAssertionError
from dash_flow.testing import (
    DashFlowFactory,
    Flow,
    check,
    click,
    expect,
    expect_absent,
    expect_changed,
    expect_present,
    expect_unchanged,
    flow,
    goto,
    matches,
    reset,
    set_prop,
)


def test_examples_app_counter_and_immutable_branching(dash_flow: DashFlowFactory) -> None:
    base = dash_flow("examples.app:app") | goto("/counter") | click("counter-btn")

    branch_a = (
        base
        | click("counter-btn", times=2)
        | expect("counter-output.children", "Clicks: 3")
        | expect_changed("counter-output.children", "Clicks: 3")
    )
    assert branch_a.get("counter-btn.n_clicks") == 3
    assert (
        branch_a.history[3].summary
        == "counter-btn.n_clicks=2, counter-output.children='Clicks: 2'; "
        "counter-btn.n_clicks=3, counter-output.children='Clicks: 3'"
    )

    # Plain functions work directly as pipe steps.
    def bump_twice(f: Flow) -> Flow:
        return f | click("counter-btn", times=2)

    base | bump_twice | expect("counter-output.children", "Clicks: 3")

    # `base` remains completely unchanged and can branch independently.
    base | expect("counter-output.children", "Clicks: 1")
    base | reset() | expect("counter-output.children", "Clicks: 0")


def test_examples_app_data_initial_callbacks_and_nested_paths(dash_flow: DashFlowFactory) -> None:
    (
        dash_flow("examples.app:app")
        | goto("/data")
        | expect("data-graph.figure.layout.title", "Revenue growth (%)")
        | expect("data-graph.figure.data.0.name", "Widget Co")
        | set_prop("data-dropdown.value", "margin")
        | expect_changed("data-graph.figure")
        | expect("data-graph.figure.layout.title", "Profit margin (%)")
        | expect(
            "data-graph.figure.data",
            matches(lambda d: isinstance(d, list) and len(d) == 3, "3 traces"),
        )
    )


def test_dynamic_children_prevent_update_and_check(dash_flow: DashFlowFactory) -> None:
    app = dash.Dash("dsl_workflow", suppress_callback_exceptions=True)
    app.layout = html.Div(
        [
            dcc.Input(id="query", value=""),
            html.Button("Search", id="search-btn", n_clicks=0),
            html.Div("idle", id="status"),
            html.Div(id="results-slot"),
        ]
    )

    @app.callback(
        Output("status", "children"),
        Output("results-slot", "children"),
        Input("search-btn", "n_clicks"),
        prevent_initial_call=True,
    )
    def run_search(n: int) -> tuple[object, object]:
        if n == 2:
            raise PreventUpdate
        if n == 3:
            return "kept-status", no_update
        return f"search:{n}", html.Div(
            [html.Div(f"result-{n}", id="result-card")],
            id="results-box",
        )

    step1 = (
        dash_flow(app)
        | expect_absent("results-box")
        | click("search-btn")
        | expect_present("results-box")
        | expect("result-card.children", "result-1")
        | expect_changed("status.children", "search:1")
        | check(lambda f: f.get("status.children") == "search:1", "status matches search:1")
    )

    # Second click raises PreventUpdate -> both status and results stay unchanged.
    step2 = (
        step1
        | click("search-btn")
        | expect_unchanged("status.children")
        | expect_unchanged("results-slot.children")
        | expect("result-card.children", "result-1")
    )

    # Third click returns no_update for results-slot -> status updates, results stay.
    (
        step2
        | click("search-btn")
        | expect_changed("status.children", "kept-status")
        | expect_unchanged("results-slot.children")
        | expect("result-card.children", "result-1")
    )


def test_flow_assertion_error_includes_trace_and_diff(dash_flow: DashFlowFactory) -> None:
    with pytest.raises(FlowAssertionError) as exc_info:
        (
            dash_flow("examples.app:app")
            | goto("/counter")
            | click("counter-btn")
            | click("counter-btn")
            | expect("counter-output.children", "Clicks: 99")
        )

    assert str(exc_info.value) == dedent("""\
    FlowAssertionError at step 5: expect('counter-output.children', 'Clicks: 99')
      Expected: 'Clicks: 99'
      Actual:   'Clicks: 2'
      Page: /counter
      Trace:
        1. flow('examples.app:app', path='/') -> ok
        2. goto('/counter') -> counter-output.children='Clicks: 0'
        3. click('counter-btn', times=1) -> counter-btn.n_clicks=1, counter-output.children='Clicks: 1'
        4. click('counter-btn', times=1) -> counter-btn.n_clicks=2, counter-output.children='Clicks: 2'
        5. expect('counter-output.children', 'Clicks: 99') -> FAILED""")  # noqa: E501


@pytest.fixture
def live_examples_url() -> Iterator[str]:
    from examples.app import app

    server = make_server("127.0.0.1", 0, app.server)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()


def test_flow_works_over_http_attach_mode(
    dash_flow: DashFlowFactory, live_examples_url: str
) -> None:
    (
        dash_flow(url=live_examples_url)
        | goto("/counter")
        | click("counter-btn", times=2)
        | expect("counter-output.children", "Clicks: 2")
    )
    (
        flow(url=live_examples_url, path="/data")
        | expect("data-graph.figure.layout.title", "Revenue growth (%)")
        | set_prop("data-dropdown.value", "margin")
        | expect("data-graph.figure.layout.title", "Profit margin (%)")
    )


def test_set_prop_on_state_only_component_before_click(dash_flow: DashFlowFactory) -> None:
    app = dash.Dash("state_only")
    app.layout = html.Div(
        [
            dcc.Input(id="query", value=""),
            html.Button("Submit", id="submit", n_clicks=0),
            html.Div("idle", id="out"),
        ]
    )

    @app.callback(
        Output("out", "children"),
        Input("submit", "n_clicks"),
        State("query", "value"),
        prevent_initial_call=True,
    )
    def run(_n: int, query: str) -> str:
        return query

    (
        dash_flow(app)
        | set_prop("query.value", "hello")
        | click("submit")
        | expect("out.children", "hello")
    )

    with pytest.raises(CallbackNotFoundError):
        dash_flow(app) | set_prop("out.children", "nope")
