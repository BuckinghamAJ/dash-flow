# dash-interaction-json

A simple multi-page [Dash](https://dash.plotly.com/) application.

## Run

```sh
uv run app.py
```

Then open http://127.0.0.1:8050 — debug mode (hot reload) is enabled.

## Pages

- `/` — Home (pages/home.py)
- `/counter` — Interactive counter (pages/counter.py)
- `/data` — Dropdown-driven chart (pages/data.py)

Pages use Dash's built-in [pages feature](https://dash.plotly.com/urls): each module in
`pages/` calls `dash.register_page(__name__, ...)` and exposes a `layout`.

## Quality checks

```sh
uv run ruff format .   # format
uv run ruff check .    # lint
uv run ty check        # type check
```
