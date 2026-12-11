"""OpsPulse multi-page Dash application for headless vs browser benchmarking."""

from __future__ import annotations

from pathlib import Path

import dash
from dash import dcc, html

app = dash.Dash(
    __name__,
    use_pages=True,
    pages_folder=str(Path(__file__).parent / "pages"),
    title="OpsPulse Benchmark App",
    suppress_callback_exceptions=True,
)

app.layout = html.Div(
    [
        dcc.Store(id="app-session-store", data={"region": "all"}),
        html.Nav(
            [
                html.A("Overview", href="/", id="nav-overview"),
                html.A("Analytics", href="/analytics", id="nav-analytics"),
                html.A("Workflow", href="/workflow", id="nav-workflow"),
                html.A("Inventory", href="/inventory", id="nav-inventory"),
                html.A("Filters", href="/filters", id="nav-filters"),
            ],
            style={
                "padding": "0.75rem 1rem",
                "borderBottom": "1px solid #ddd",
                "display": "flex",
                "gap": "1rem",
            },
        ),
        dash.page_container,
    ]
)

if __name__ == "__main__":
    app.run(debug=False)
