"""Workflow page testing dynamic children, PreventUpdate, and partial no_update."""

from __future__ import annotations

import dash
from dash import Input, Output, State, dcc, html, no_update
from dash.exceptions import PreventUpdate

dash.register_page(__name__, path="/workflow", name="Workflow")

layout = html.Div(
    [
        html.H1("Workflow Runner"),
        html.P("Run a query or test noop/partial update branches."),
        dcc.Input(id="wf-query", value="", type="text", debounce=False),
        html.Button("Run Search", id="wf-search-btn", n_clicks=0, style={"marginLeft": "0.5rem"}),
        html.Div("idle", id="wf-status", style={"marginTop": "0.75rem"}),
        html.Div(id="wf-results-container", style={"marginTop": "0.75rem"}),
    ],
    style={"padding": "1rem"},
)


@dash.callback(
    Output("wf-status", "children"),
    Output("wf-results-container", "children"),
    Input("wf-search-btn", "n_clicks"),
    State("wf-query", "value"),
    prevent_initial_call=True,
)
def run_workflow(n_clicks: int | None, query: str | None) -> tuple[object, object]:
    if not n_clicks or query == "noop":
        raise PreventUpdate
    if query == "partial":
        return "partial-ok", no_update
    term = query or "all"
    results = html.Div(
        [html.Div(f"Item {idx}: {term}", id=f"wf-item-{idx}") for idx in range(1, 4)],
        id="wf-results-list",
    )
    return f"found:{term}", results
