---
name: dash-flow
description: Inspect, interact with, and verify Plotly Dash apps headlessly as JSON using the `dash-flow` (`dflow`) CLI. Use whenever building, debugging, testing, or modifying a Dash app, its layouts, pages, or callbacks instead of launching a browser or Playwright.
---

# dash-flow

Run `dash-flow` (or its short alias `dflow`, or `uv run dash-flow` in a `uv` project) to inspect and test Dash apps in-process without a browser.

## Target App Selection
- Default: `DASH_FLOW_APP` / `[tool.dash-flow].app` in `pyproject.toml`, else `./app.py` (`app`).
- Module spec: `--app pkg.module:app`
- Running server: `--url http://localhost:8050` or `export DASH_FLOW_URL=http://localhost:8050` (supports all commands except `pages` and `health`).
- CI flags: `-q`/`--quiet` (suppress stderr notices), `--compact` (single-line JSON), `health --strict` (fail on warnings).

## Commands
```sh
dash-flow health [--strict]                                   # Verify app imports, pages load, callback IDs exist (exit 1 on fail)
dash-flow pages                                               # List registered page paths
dash-flow snapshot --path /data                               # Page UI tree: component types, IDs, props, triggers, updated_by
dash-flow snapshot --path /data --format flat                 # Flat list of components with role (input|output|state|static)
dash-flow snapshot --path /data --frontend                    # Include style and className props
dash-flow callbacks                                           # List callbacks: output, inputs, state, input_values (from options), notes
dash-flow set <id>.<prop>=<val>                               # Change input, run triggered callbacks, return diff (before/after)
dash-flow explore <id>.<prop>                                 # Run callbacks across all known options of an input
dash-flow invoke --output <id>.<prop> [--set <id>.<prop>=<v>] # Run specific callback and return raw output
```

## Stateful Multi-Step Workflow (Daemon)
In-process runs are stateless. Use `dash-flow serve` for multi-step interactions (e.g. accumulating `n_clicks`, chaining `set` calls):
```sh
dash-flow serve [--app MODULE:VAR]   # Start background daemon (auto-reloads on source edit & resets session)
dash-flow set counter-btn.n_clicks=1 # Persisted in daemon session
dash-flow snapshot --path /counter   # Reflects session state
dash-flow session                    # Show remembered state overrides
dash-flow session reset              # Reset state to initial layout
dash-flow serve --status | --stop    # Check or stop daemon
```
Commands auto-attach when a daemon is running for the target app.

## Agent Workflow
1. Run `dash-flow health` after edits to catch broken IDs, missing defaults, or import errors immediately.
2. Run `dash-flow snapshot --path <path>` to inspect component IDs and callback wiring before editing.
3. Verify callback logic with `dash-flow set` or `dash-flow explore` instead of starting a browser.
4. Dict IDs & pattern matching (`MATCH`/`ALL`/`ALLSMALLER`) work directly via JSON IDs (e.g. `dflow set '{"type":"filter-select","index":0}.value=east'`). Clientside callbacks are flagged in `callbacks`/`not_run` and cannot be executed by `dash-flow`.
