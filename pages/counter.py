"""Interactive counter page."""

import dash
from dash import Input, Output, html

dash.register_page(__name__, path="/counter", name="Counter")

layout = html.Div(
    [
        html.H1("Counter"),
        html.P("A simple interactive example."),
        html.Button("Add 1", id="counter-btn", n_clicks=0),
        html.Div("Clicks: 0", id="counter-output", style={"marginTop": "1rem"}),
    ],
    style={"padding": "1rem"},
)


@dash.callback(Output("counter-output", "children"), Input("counter-btn", "n_clicks"))
def update_counter(n_clicks: int | None) -> str:
    return f"Clicks: {n_clicks or 0}"
