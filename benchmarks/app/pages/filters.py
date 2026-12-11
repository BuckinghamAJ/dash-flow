"""Dynamic pattern-matching alert rules page (`MATCH`, `ALL`, `ALLSMALLER`)."""

from __future__ import annotations

import dash
from dash import ALL, ALLSMALLER, MATCH, Input, Output, State, ctx, dcc, html

from benchmarks.app.data import PM_INITIAL_VALUES, PM_REGIONS

dash.register_page(__name__, path="/filters", name="Filters")


def _rule_row(index: int, value: str) -> html.Div:
    return html.Div(
        [
            dcc.Dropdown(
                id={"type": "pm-region", "index": index},
                options=list(PM_REGIONS),
                value=value,
                clearable=False,
                style={"maxWidth": "14rem"},
            ),
            html.Span(f"Rule {index}: {value}", id={"type": "pm-label", "index": index}),
            html.Span("prior: none", id={"type": "pm-prior", "index": index}),
        ],
        id={"type": "pm-row", "index": index},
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
        html.H1("Alert Rules"),
        html.P("Dynamic pattern-matching rules (MATCH, ALL, ALLSMALLER)."),
        html.Div(
            [
                html.Button("Add Rule", id="pm-add-btn", n_clicks=0),
                html.Button("Remove Rule", id="pm-remove-btn", n_clicks=0),
                html.Button("Reset Rules", id="pm-reset-btn", n_clicks=0),
            ],
            style={"display": "flex", "gap": "0.5rem", "marginBottom": "1rem"},
        ),
        html.Div(
            [_rule_row(idx, val) for idx, val in enumerate(PM_INITIAL_VALUES)],
            id="pm-rule-list",
            style={"display": "flex", "flexDirection": "column", "gap": "0.5rem"},
        ),
        html.Div(
            "Rules (3): 0=na, 1=eu, 2=apac",
            id="pm-summary",
            style={"marginTop": "0.75rem", "fontWeight": "bold"},
        ),
    ],
    style={"padding": "1rem"},
)


@dash.callback(
    Output("pm-rule-list", "children"),
    Input("pm-add-btn", "n_clicks"),
    Input("pm-remove-btn", "n_clicks"),
    State("pm-rule-list", "children"),
    prevent_initial_call=True,
)
def update_rule_rows(
    _add_clicks: int,
    _remove_clicks: int,
    children: list[object] | None,
) -> list[object] | dash.NoUpdate:
    rows = list(children) if isinstance(children, list) else []
    if ctx.triggered_id == "pm-remove-btn":
        if not rows:
            return dash.no_update
        return rows[:-1]
    next_index = max((_row_index(row) for row in rows), default=-1) + 1
    rows.append(_rule_row(next_index, PM_REGIONS[next_index % len(PM_REGIONS)]))
    return rows


@dash.callback(
    Output({"type": "pm-region", "index": ALL}, "value"),
    Input("pm-reset-btn", "n_clicks"),
    State({"type": "pm-region", "index": ALL}, "id"),
    prevent_initial_call=True,
)
def reset_all_rules(_reset_clicks: int, ids: list[dict[str, object]]) -> list[str]:
    return ["na" for _ in ids]


@dash.callback(
    Output({"type": "pm-label", "index": MATCH}, "children"),
    Output({"type": "pm-prior", "index": MATCH}, "children"),
    Input({"type": "pm-region", "index": MATCH}, "value"),
    Input({"type": "pm-region", "index": ALLSMALLER}, "value"),
    State({"type": "pm-region", "index": MATCH}, "id"),
)
def update_rule_row(
    value: str,
    prior_values: list[str],
    cid: dict[str, object],
) -> tuple[str, str]:
    prior = ", ".join(prior_values) if prior_values else "none"
    return f"Rule {cid['index']}: {value}", f"prior: {prior}"


@dash.callback(
    Output("pm-summary", "children"),
    Input({"type": "pm-region", "index": ALL}, "value"),
    State({"type": "pm-region", "index": ALL}, "id"),
)
def update_rule_summary(values: list[str], ids: list[dict[str, object]]) -> str:
    if not values:
        return "Rules (0): none"
    parts = [f"{cid['index']}={val}" for cid, val in zip(ids, values, strict=True)]
    return f"Rules ({len(values)}): {', '.join(parts)}"
