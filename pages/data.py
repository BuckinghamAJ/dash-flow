"""Data page with a simple interactive dropdown chart."""

import dash
from dash import Input, Output, dcc, html

dash.register_page(__name__, path="/data", name="Data")

YEARS = [2019, 2020, 2021, 2022, 2023]

METRICS: dict[str, str] = {
    "growth": "Revenue growth (%)",
    "margin": "Profit margin (%)",
}

DATA: dict[str, dict[str, list[float]]] = {
    "Widget Co": {
        "growth": [12.0, 8.0, 15.0, 22.0, 18.0],
        "margin": [20.0, 18.0, 19.0, 21.0, 23.0],
    },
    "Gadget Inc": {
        "growth": [5.0, -2.0, 4.0, 9.0, 14.0],
        "margin": [10.0, 9.0, 11.0, 12.0, 15.0],
    },
    "Sprocket Ltd": {
        "growth": [30.0, 25.0, 10.0, 6.0, 3.0],
        "margin": [35.0, 30.0, 22.0, 18.0, 15.0],
    },
}

layout = html.Div(
    [
        html.H1("Data"),
        html.P("Pick a metric to plot."),
        dcc.Dropdown(
            id="data-dropdown",
            options=list(METRICS),
            value="growth",
            clearable=False,
            style={"maxWidth": "20rem"},
        ),
        dcc.Graph(id="data-graph"),
    ],
    style={"padding": "1rem"},
)


@dash.callback(Output("data-graph", "figure"), Input("data-dropdown", "value"))
def update_graph(metric: str) -> dict:
    fig = {
        "data": [
            {
                "type": "scatter",
                "mode": "lines+markers",
                "name": name,
                "x": YEARS,
                "y": series[metric],
            }
            for name, series in DATA.items()
        ],
        "layout": {
            "title": METRICS[metric],
            "legend": {"orientation": "h"},
            "yaxis": {"ticksuffix": "%"},
        },
    }
    return fig
