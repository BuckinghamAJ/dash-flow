"""Inventory page with a 25-SKU deterministic catalog and filter/reset actions."""

from __future__ import annotations

import dash
from dash import Input, Output, State, ctx, dcc, html, no_update

from benchmarks.app.data import CATALOG

dash.register_page(__name__, path="/inventory", name="Inventory")


def _render_rows(warehouse: str, threshold: int) -> tuple[str, list[html.Div]]:
    matched = [
        (sku, wh, stock) for sku, wh, stock in CATALOG if wh == warehouse and stock <= threshold
    ]
    summary = f"warehouse={warehouse} | threshold={threshold} | matches={len(matched)}"
    rows = [
        html.Div(
            f"{sku} ({wh}): {stock} units",
            id=f"inv-row-{sku.lower()}",
        )
        for sku, wh, stock in matched
    ]
    return summary, rows


INITIAL_SUMMARY, INITIAL_ROWS = _render_rows("west", 50)

layout = html.Div(
    [
        html.H1("Inventory"),
        html.P("Filter 25 SKUs by warehouse and stock threshold."),
        dcc.Dropdown(
            id="inv-warehouse",
            options=["west", "east", "central"],
            value="west",
            clearable=False,
            style={"maxWidth": "16rem"},
        ),
        dcc.Input(
            id="inv-threshold",
            type="number",
            value=50,
            style={"marginTop": "0.5rem"},
        ),
        html.Div(
            [
                html.Button("Apply Filter", id="inv-apply-btn", n_clicks=0),
                html.Button(
                    "Reset",
                    id="inv-reset-btn",
                    n_clicks=0,
                    style={"marginLeft": "0.5rem"},
                ),
            ],
            style={"marginTop": "0.75rem"},
        ),
        html.Div(INITIAL_SUMMARY, id="inv-table-summary", style={"marginTop": "0.75rem"}),
        html.Div(INITIAL_ROWS, id="inv-rows", style={"marginTop": "0.5rem"}),
    ],
    style={"padding": "1rem"},
)


@dash.callback(
    Output("inv-table-summary", "children"),
    Output("inv-rows", "children"),
    Output("inv-warehouse", "value"),
    Output("inv-threshold", "value"),
    Input("inv-apply-btn", "n_clicks"),
    Input("inv-reset-btn", "n_clicks"),
    State("inv-warehouse", "value"),
    State("inv-threshold", "value"),
)
def filter_inventory(
    _apply_clicks: int | None,
    _reset_clicks: int | None,
    warehouse: str | None,
    threshold: int | float | None,
) -> tuple[str, list[html.Div], object, object]:
    if ctx.triggered_id == "inv-reset-btn":
        summary, rows = _render_rows("west", 50)
        return summary, rows, "west", 50

    wh = warehouse if warehouse in {"west", "east", "central"} else "west"
    limit = int(threshold) if threshold is not None else 50
    summary, rows = _render_rows(wh, limit)
    return summary, rows, no_update, no_update
