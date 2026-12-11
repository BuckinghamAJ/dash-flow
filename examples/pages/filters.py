"""Pattern-matching filter rows page (`MATCH`, `ALL`, `ALLSMALLER`)."""

from __future__ import annotations

import dash
from dash import ALL, ALLSMALLER, MATCH, Input, Output, State, ctx, dcc, html

dash.register_page(__name__, path="/filters", name="Filters")

REGIONS = ["north", "south", "east", "west"]


def _filter_row(index: int, value: str = "north") -> html.Div:
    return html.Div(
        [
            dcc.Dropdown(
                id={"type": "filter-select", "index": index},
                options=REGIONS,
                value=value,
                clearable=False,
                style={"maxWidth": "14rem"},
            ),
            html.Span(
                f"Region: {value}",
                id={"type": "filter-label", "index": index},
            ),
            html.Span(
                "prior: none",
                id={"type": "filter-history", "index": index},
            ),
        ],
        id={"type": "filter-row", "index": index},
        style={"display": "flex", "gap": "1rem", "alignItems": "center"},
    )


def _row_index(child: object) -> int:
    if not isinstance(child, dict):
        return -1
    props = child.get("props")
    if not isinstance(props, dict):
        return -1
    raw_id = props.get("id")
    if isinstance(raw_id, dict) and isinstance(raw_id.get("index"), int):
        return raw_id["index"]
    return -1


layout = html.Div(
    [
        html.H1("Filters"),
        html.P("Dynamic pattern-matching filters (MATCH, ALL, ALLSMALLER)."),
        html.Div(
            [
                html.Button("Add Filter", id="add-filter-btn", n_clicks=0),
                html.Button("Remove Filter", id="remove-filter-btn", n_clicks=0),
            ],
            style={"display": "flex", "gap": "0.5rem", "marginBottom": "1rem"},
        ),
        html.Div(
            [_filter_row(0, "north"), _filter_row(1, "south")],
            id="filter-list",
            style={"display": "flex", "flexDirection": "column", "gap": "0.5rem"},
        ),
        html.Div(
            "Active (2): 0=north, 1=south",
            id="filter-summary",
            style={"marginTop": "1rem", "fontWeight": "bold"},
        ),
    ],
    style={"padding": "1rem"},
)


@dash.callback(
    Output("filter-list", "children"),
    Input("add-filter-btn", "n_clicks"),
    Input("remove-filter-btn", "n_clicks"),
    State("filter-list", "children"),
    prevent_initial_call=True,
)
def update_filter_rows(
    _add_clicks: int,
    _remove_clicks: int,
    children: list[object] | None,
) -> list[object] | dash.NoUpdate:
    rows = list(children) if isinstance(children, list) else []
    if ctx.triggered_id == "remove-filter-btn":
        if not rows:
            return dash.no_update
        return rows[:-1]
    next_index = max((_row_index(row) for row in rows), default=-1) + 1
    rows.append(_filter_row(next_index, "east"))
    return rows


@dash.callback(
    Output({"type": "filter-label", "index": MATCH}, "children"),
    Output({"type": "filter-history", "index": MATCH}, "children"),
    Input({"type": "filter-select", "index": MATCH}, "value"),
    State({"type": "filter-select", "index": ALLSMALLER}, "value"),
)
def update_row_label(value: str, prior_values: list[str]) -> tuple[str, str]:
    prior = ", ".join(prior_values) if prior_values else "none"
    return f"Region: {value}", f"prior: {prior}"


@dash.callback(
    Output("filter-summary", "children"),
    Input({"type": "filter-select", "index": ALL}, "value"),
    State({"type": "filter-select", "index": ALL}, "id"),
)
def update_filter_summary(values: list[str], ids: list[dict[str, object]]) -> str:
    if not values:
        return "Active (0): none"
    parts = [f"{cid['index']}={val}" for cid, val in zip(ids, values, strict=True)]
    return f"Active ({len(values)}): {', '.join(parts)}"
