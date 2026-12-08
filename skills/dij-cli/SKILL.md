---
name: dij-cli
description: Inspect, interact with, and verify Plotly Dash apps headlessly as JSON using the `dij` CLI (`dash-interaction-json`). Use whenever building, debugging, testing, or modifying a Dash app, its layouts, pages, or callbacks instead of launching a browser or Playwright.
---

# dij-cli

Run `dij` (or `uv run dij` in a `uv` project) to inspect and test Dash apps in-process (ms per call, no browser).

## Target App Selection
- Default: loads `app` from `./app.py`.
- Module spec: `--app pkg.module:app`
- Running server: `--url http://localhost:8050` or `export DIJ_URL=http://localhost:8050` (supports all commands except `pages` and `health`).

## Commands
```sh
dij health                                              # Verify app imports, pages load, callback IDs exist, starting values resolvable (exit 1 on fail)
dij pages                                               # List registered page paths
dij snapshot --path /data                               # Page UI tree: component types, IDs, props, triggers, updated_by
dij snapshot --path /data --format flat                 # Flat list of components with role (input|output|state|static)
dij snapshot --path /data --frontend                    # Include style and className props
dij callbacks                                           # List callbacks: output, inputs, state, input_values (from options), notes
dij set <id>.<prop>=<val>                               # Change input, run triggered callbacks, return diff (before/after)
dij explore <id>.<prop>                                 # Run callbacks across all known options of an input
dij invoke --output <id>.<prop> [--set <id>.<prop>=<v>] # Run specific callback and return raw output
```

## Stateful Multi-Step Workflow (Daemon)
In-process runs are stateless. Use `dij serve` for multi-step interactions (e.g. accumulating `n_clicks`, chaining `set` calls):
```sh
dij serve [--app MODULE:VAR]   # Start background daemon (auto-reloads on source edit & resets session)
dij set counter-btn.n_clicks=1 # Persisted in daemon session
dij snapshot --path /counter   # Reflects session state
dij session                    # Show remembered state overrides
dij session reset              # Reset state to initial layout
dij serve --status | --stop    # Check or stop daemon
```
Commands auto-attach when a daemon is running for the target app.

## Agent Workflow
1. Run `dij health` after edits to catch broken IDs, missing defaults, or import errors immediately.
2. Run `dij snapshot --path <path>` to inspect component IDs and callback wiring before editing.
3. Verify callback logic with `dij set` or `dij explore` instead of starting a browser.
4. Note: Clientside and pattern-matching (`MATCH`/`ALL`) callbacks are flagged in `callbacks`/`not_run` and cannot be executed by `dij`.
