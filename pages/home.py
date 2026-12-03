"""Home page."""

import dash
from dash import dcc, html

dash.register_page(__name__, path="/", name="Home")

layout = html.Div(
    [
        html.H1("Welcome"),
        html.P(
            "This is a simple multi-page Dash app. "
            "Use the nav bar above, or the links below, to explore the pages."
        ),
        dcc.Link(html.Button("Go to Counter"), href="/counter"),
        html.Span(" "),
        dcc.Link(html.Button("Go to Data"), href="/data"),
    ],
    style={"padding": "1rem"},
)
