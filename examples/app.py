"""Simple multi-page Dash application.

Run with: uv run app.py
"""

import dash

app = dash.Dash(
    __name__,
    use_pages=True,
    title="Dash Multi-Page App",
    suppress_callback_exceptions=True,
)

app.layout = dash.html.Div(
    [
        dash.html.Div(
            [
                dash.html.A("Home", href="/", style={"marginRight": "1rem"}),
                dash.html.A("Counter", href="/counter", style={"marginRight": "1rem"}),
                dash.html.A("Data", href="/data", style={"marginRight": "1rem"}),
                dash.html.A("Filters", href="/filters"),
            ],
            style={
                "padding": "1rem",
                "borderBottom": "1px solid #ddd",
                "display": "flex",
                "gap": "1rem",
            },
        ),
        dash.page_container,
    ]
)

if __name__ == "__main__":
    app.run(debug=True)
