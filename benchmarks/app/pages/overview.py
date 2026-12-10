"""Overview page with region selector and KPI cards."""

from __future__ import annotations

import dash
from dash import Input, Output, dcc, html

from benchmarks.app.data import REGION_METRICS

dash.register_page(__name__, path="/", name="Overview")

layout = html.Div(
    [
        html.H1("OpsPulse Overview"),
        html.P("Select an operating region to update live KPIs."),
        dcc.Dropdown(
            id="overview-region",
            options=list(REGION_METRICS),
            value="all",
            clearable=False,
            style={"maxWidth": "18rem"},
        ),
        html.Div(
            [
                html.Div([html.Span("Revenue: "), html.Strong("$4.82M", id="kpi-revenue")]),
                html.Div([html.Span("Orders: "), html.Strong("18,420", id="kpi-orders")]),
                html.Div(
                    [html.Span("Status: "), html.Strong("Healthy (4/4 regions)", id="kpi-status")]
                ),
            ],
            style={"marginTop": "1rem", "display": "grid", "gap": "0.5rem"},
        ),
    ],
    style={"padding": "1rem"},
)


@dash.callback(
    Output("app-session-store", "data"),
    Output("kpi-revenue", "children"),
    Output("kpi-orders", "children"),
    Output("kpi-status", "children"),
    Input("overview-region", "value"),
)
def update_overview(region: str) -> tuple[dict[str, str], str, str, str]:
    key = region if region in REGION_METRICS else "all"
    revenue, orders, status = REGION_METRICS[key]
    return {"region": key}, revenue, orders, status
