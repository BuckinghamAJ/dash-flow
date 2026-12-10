"""Analytics page with a 2-stage cascading callback and standard/dense chart modes."""

from __future__ import annotations

import dash
from dash import Input, Output, dcc, html

from benchmarks.app.data import METRIC_BASE, METRIC_LABELS, SEGMENT_MULTIPLIER, SERIES_NAMES

dash.register_page(__name__, path="/analytics", name="Analytics")

layout = html.Div(
    [
        html.H1("Analytics"),
        html.P("Configure metric, customer segment, and chart density."),
        dcc.Dropdown(
            id="analytics-metric",
            options=list(METRIC_LABELS),
            value="revenue",
            clearable=False,
            style={"maxWidth": "18rem"},
        ),
        dcc.RadioItems(
            id="analytics-segment",
            options=["all", "enterprise", "smb"],
            value="all",
            inline=True,
            style={"marginTop": "0.75rem", "display": "flex", "gap": "1rem"},
        ),
        dcc.Dropdown(
            id="analytics-density",
            options=["standard", "dense"],
            value="standard",
            clearable=False,
            style={"maxWidth": "18rem", "marginTop": "0.75rem"},
        ),
        dcc.Store(
            id="analytics-filtered-store",
            data={"metric": "revenue", "segment": "all", "points": 12},
        ),
        html.Div(
            "metric=revenue | segment=all | points=12",
            id="analytics-summary",
            style={"marginTop": "0.75rem", "fontWeight": "600"},
        ),
        dcc.Graph(id="analytics-chart"),
    ],
    style={"padding": "1rem"},
)


@dash.callback(
    Output("analytics-filtered-store", "data"),
    Input("analytics-metric", "value"),
    Input("analytics-segment", "value"),
    Input("analytics-density", "value"),
)
def compute_filter_state(metric: str, segment: str, density: str) -> dict[str, str | int]:
    points = 500 if density == "dense" else 12
    return {
        "metric": metric if metric in METRIC_LABELS else "revenue",
        "segment": segment if segment in SEGMENT_MULTIPLIER else "all",
        "points": points,
    }


@dash.callback(
    Output("analytics-chart", "figure"),
    Output("analytics-summary", "children"),
    Input("analytics-filtered-store", "data"),
)
def render_analytics_chart(payload: dict[str, str | int]) -> tuple[dict, str]:
    metric = str(payload.get("metric", "revenue"))
    segment = str(payload.get("segment", "all"))
    points = int(payload.get("points", 12))
    mult = SEGMENT_MULTIPLIER.get(segment, 1.0)
    bases = METRIC_BASE.get(metric, METRIC_BASE["revenue"])
    x_vals = list(range(1, points + 1))

    traces = [
        {
            "type": "scatter",
            "mode": "lines",
            "name": name,
            "x": x_vals,
            "y": [round((base + ((idx * 7) % 19) * 0.5) * mult, 2) for idx in range(points)],
        }
        for name, base in zip(SERIES_NAMES, bases, strict=True)
    ]

    figure = {
        "data": traces,
        "layout": {
            "title": {"text": f"{METRIC_LABELS.get(metric, 'Metric')} ({segment})"},
            "legend": {"orientation": "h"},
        },
    }
    summary = f"metric={metric} | segment={segment} | points={points}"
    return figure, summary
