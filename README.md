# dash-flow

**Headless inspection, stateful interaction, and pipe-driven workflow testing for Plotly Dash apps—built for both humans and AI agents.**

`dash-flow` (alias `dflow`) talks directly to your Dash app's real JSON endpoints (`/_dash-layout`, `/_dash-dependencies`, and `/_dash-update-component`) in-process without launching a browser or Playwright. You get clean, wiring-annotated JSON on the CLI, a hot-reloading stateful daemon for multi-step sessions, an HTTP attach mode for live servers, and a Python pipe DSL (`|`) with an auto-registered `dash_flow` pytest fixture.

---

## Table of Contents

- [Why `dash-flow`?](#why-dash-flow)
- [Benchmarks](#benchmarks)
- [Install & Quick Start](#install--quick-start)
- [AI Agent Skill](#ai-agent-skill)
- [Workflow Testing with the Pipe DSL (`dash_flow.testing`)](#workflow-testing-with-the-pipe-dsl-dash_flowtesting)
  - [Targets & Entry Points](#targets--entry-points)
  - [The Power of Piping (`|`) & Custom Reusable Steps](#the-power-of-piping--custom-reusable-steps)
  - [Zero-Cost Branching](#zero-cost-branching)
  - [Comprehensive State Verification Reference](#comprehensive-state-verification-reference)
  - [Deep Nested Dot-Path Assertions](#deep-nested-dot-path-assertions)
  - [Verifying Dynamic UI, `PreventUpdate`, and Partial `no_update`](#verifying-dynamic-ui-preventupdate-and-partial-no_update)
  - [Diagnostic Failure Traces (`FlowAssertionError`)](#diagnostic-failure-traces-flowassertionerror)
- [What the State-Simulation Engine Verifies Under the Hood](#what-the-state-simulation-engine-verifies-under-the-hood)
- [The `dash-flow` (`dflow`) CLI](#the-dash-flow-dflow-cli)
  - [Target Resolution](#target-resolution)
- [Execution Modes](#execution-modes)
  - [1. In-Process Mode (Default)](#1-in-process-mode-default)
  - [2. Stateful Daemon Mode (`dash-flow serve`)](#2-stateful-daemon-mode-dash-flow-serve)
  - [3. Attach Mode (`--url` / `DASH_FLOW_URL`)](#3-attach-mode---url--dash_flow_url)
- [Configuration (`pyproject.toml` & Environment Variables)](#configuration-pyprojecttoml--environment-variables)
- [CLI Command Reference & Output Formats](#cli-command-reference--output-formats)
- [CLI Piping & Shell Automation (`jq`)](#cli-piping--shell-automation-jq)
- [Why Not Just Use Dash's Raw JSON Directly?](#why-not-just-use-dashs-raw-json-directly)
- [Programmatic Python API & Typed Errors](#programmatic-python-api--typed-errors)
- [Known Limitations](#known-limitations)
- [Development & Contributing](#development--contributing)

---

## Why `dash-flow`?

Calling Dash callbacks directly in Python misses layout wiring, `State` lookups, `prevent_initial_call`, cascades, and dynamic children; spinning up Playwright is slow, flaky, and floods AI context windows with DOM noise.

`dash-flow` hits Dash's real Flask endpoints in-process (or over HTTP)—giving you deterministic CLI JSON, a hot-reloading daemon, and a pipe-driven (`|`) pytest DSL with zero browser.

---

## Benchmarks

Benchmarked against a 5-page Dash app ([`benchmarks/app/`](https://github.com/BuckinghamAJ/dash-flow/blob/main/benchmarks/app/app.py)) with `dcc.Store` cascades, dynamic `children`, `PreventUpdate`/`no_update`, a 25-SKU filter table, pattern-matching alert rules (`MATCH`, `ALL`, `ALLSMALLER`), and a 500-point × 3-trace Plotly figure (Linux x86_64, Python 3.12, Dash 4.5.2, Chromium 158):

![dash-flow vs Playwright vs Dash Selenium benchmarks](https://raw.githubusercontent.com/BuckinghamAJ/dash-flow/main/docs/assets/benchmark_headline.png)

| Workload | `dash-flow` (in-process) | Playwright (Chromium) | `dash[testing]` (`dash_duo` / Selenium) |
|---|---|---|---|
| **Core 6-test workflow suite** | **3.01 s** (`91.7 MB` RSS) | 13.29 s (**4.4x slower**, `1,316 MB`) | 46.58 s (**15.5x slower**, `1,422 MB`) |
| **60-test scaled suite** | **3.27 s** (`92.4 MB` RSS) | 84.97 s (**26.0x slower**, `1,389 MB`) | 420.84 s (**128.8x slower**, `1,465 MB`) |
| **240-test heavy-load stress** | **6.79 s** (`28.3 ms/test`, `93.7 MB`) | *not run (~5.7 min est.)* | *not run (~28 min est.)* |
| **Pattern-matching suite (6 tests)** | **2.79 s** (`91.9 MB` RSS) | 12.79 s (**4.6x slower**, `1,267 MB`) | 86.37 s (**31.0x slower**, `1,358 MB`) |
| **Pattern-matching stress (60 tests)** | **7.20 s** (`119.9 ms/test`, `92.8 MB`) | *not run (~2.1 min est.)* | *not run (~14.4 min est.)* |
| **Dense 500-pt chart (6 updates)** | **2.45 s** (`92.0 MB` RSS) | 22.26 s (**9.1x slower**, `1,346 MB`) | 64.86 s (**26.5x slower**, `1,429 MB`) |
| **AI agent inspection (5 pages)** | **2,469 est. tokens** (`7.55 ms`, `dflow snapshot`) | 126,346 est. tokens (`1,206 ms`, DOM HTML) | — |

> **Notes:**
> - **Stress runs:** Browser runs were capped at 60 tests for the core workflow (and 6 tests for pattern matching) so the harness stays practical to re-run; extrapolating linearly from the measured runs, 240 core workflow tests would take ~5.7 min (Playwright) and ~28 min (`dash_duo`), and 60 pattern-matching tests would take ~2.1 min and ~14.4 min respectively.
> - **Scope:** `dash-flow` tests server-side callbacks (including `MATCH`/`ALL`/`ALLSMALLER`), layout wiring, and state propagation in-process; clientside JS callbacks, computed CSS, and browser-only rendering still require a real browser such as Playwright.

See **[`docs/benchmarks.md`](https://github.com/BuckinghamAJ/dash-flow/blob/main/docs/benchmarks.md)** for full methodology, heavy-load scaling curves, pattern-matching & dense-chart breakdowns, per-page token tables, and reproduction commands (`uv sync --group bench`).

---

## Install & Quick Start

Requires Python 3.12+ (`dash>=3.0.0`, `pydantic>=2.10.0`).

```sh
uv add python-dash-flow
# or with pip:
pip install python-dash-flow
```

The PyPI distribution is `python-dash-flow`. Once installed, the Python package is imported as `dash_flow`, the pytest fixture is `dash_flow` (automatically registered via the `pytest11` entry point—no `conftest.py` setup required), and both `dash-flow` and the short alias `dflow` are installed as CLI commands.

### CLI quick start (using the included example app)

```sh
# 1. Verify the app imports, all pages load, and every callback ID exists
dash-flow health --app examples.app:app

# 2. Inspect a page as clean, wiring-annotated JSON (using the short alias `dflow`)
dflow snapshot --path /data --app examples.app:app

# 3. Change an input and inspect the diff + triggered outputs
dflow set data-dropdown.value=margin --app examples.app:app

# 4. Sweep every option of a dropdown/input in one command
dflow explore data-dropdown.value --app examples.app:app
```

### Pytest quick start

```python
from dash_flow.testing import (
    DashFlowFactory,
    expect,
    expect_changed,
    goto,
    matches,
    set_prop,
)


def test_data_page_metric_switch(dash_flow: DashFlowFactory) -> None:
    (
        dash_flow("examples.app:app")
        | goto("/data")
        | expect("data-graph.figure.layout.title", "Revenue growth (%)")
        | expect("data-graph.figure.data.0.name", "Widget Co")
        | set_prop("data-dropdown.value", "margin")
        | expect_changed("data-graph.figure")
        | expect("data-graph.figure.layout.title", "Profit margin (%)")
        | expect(
            "data-graph.figure.data",
            matches(lambda d: isinstance(d, list) and len(d) == 3, "3 traces"),
        )
    )
```

---

## AI Agent Skill

This repository includes a ready-to-use agent skill at **[`skills/dash-flow/SKILL.md`](https://github.com/BuckinghamAJ/dash-flow/blob/main/skills/dash-flow/SKILL.md)** so coding agents automatically reach for `dash-flow` (`dflow`) instead of launching a browser or Playwright.

---

## Workflow Testing with the Pipe DSL (`dash_flow.testing`)

### Targets & Entry Points

Use the auto-registered **`dash_flow`** fixture inside pytest:

```python
# Inside pytest: dash_flow(target=None, *, url=None, path="/", run_initial=True)
dash_flow(app)  # 1. In-process dash.Dash instance
dash_flow("examples.app:app")  # 2. Module spec ("pkg.mod:var" or "path/to/app.py:var")
dash_flow(app_session)  # 3. Existing AppSession
dash_flow(url="http://localhost:8050")  # 4. Live Dash server over HTTP
dash_flow()  # 5. Configured target from DASH_FLOW_APP/URL or [tool.dash-flow]
```

- `path`: Initial page path to load (default `"/"`).
- `run_initial`: Whether to execute `prevent_initial_call=False` callbacks on mount and after `goto(...)` / `reset()` (default `True`).

> Outside pytest (e.g., standalone smoke-test scripts, CI scripts, or a REPL), import `flow` from `dash_flow.testing`—it is the underlying function `dash_flow` returns and accepts the same target and keyword options.

### The Power of Piping (`|`) & Custom Reusable Steps

Every pipe step has the exact signature:

```python
type Step = Callable[[Flow], Flow]
```

Because `Flow.__or__` simply calls `step(self)`, **any plain Python function taking a `Flow` and returning a `Flow` plugs directly into `|`**—no base classes, plugins, or wrappers needed. You can compose domain-specific journeys out of small steps and reuse them across your entire test suite:

```python
from dash_flow.testing import DashFlowFactory, Flow, click, expect, goto, set_prop


def open_counter_at(clicks: int):
    def _step(f: Flow) -> Flow:
        stepped = f | goto("/counter")
        return stepped | click("counter-btn", times=clicks) if clicks else stepped

    return _step


def switch_to_margin(f: Flow) -> Flow:
    return f | goto("/data") | set_prop("data-dropdown.value", "margin")


def test_reusable_journeys(dash_flow: DashFlowFactory) -> None:
    (
        dash_flow("examples.app:app")
        | open_counter_at(3)
        | expect("counter-output.children", "Clicks: 3")
        | switch_to_margin
        | expect("data-graph.figure.layout.title", "Profit margin (%)")
    )
```

### Zero-Cost Branching

Piping `flow | step` never mutates `flow`; it returns a brand-new `Flow` snapshot with updated `state`, `last_changes`, `last_not_run`, and `history`.

That makes **shared setup + branching** trivial and completely immune to test-order or state-leak bugs:

```python
def test_counter_and_branching(dash_flow: DashFlowFactory) -> None:
    base = dash_flow("examples.app:app") | goto("/counter") | click("counter-btn")

    # Branch A clicks twice more
    branch_a = (
        base
        | click("counter-btn", times=2)
        | expect("counter-output.children", "Clicks: 3")
        | expect_changed("counter-output.children", "Clicks: 3")
    )
    assert branch_a.get("counter-btn.n_clicks") == 3

    # `base` is untouched and can branch independently
    base | expect("counter-output.children", "Clicks: 1")
    base | reset() | expect("counter-output.children", "Clicks: 0")
```

Notice that `base` did not have to re-import the app or replay login/setup steps for each branch—each branch forks cleanly from the `base` `Flow` value.

### Comprehensive State Verification Reference

All helpers are exported from `dash_flow.testing`:

#### Action Steps

| Step | What it does |
|---|---|
| `goto(path, *, run_initial=True)` | Navigates the flow to `path` and optionally runs `prevent_initial_call=False` callbacks (and cascades) for that page. |
| `set_prop("id.prop", value)` | Sets `id.prop` to `value`, runs every triggered callback and downstream cascade, and records both input and output values in `state`. |
| `click("component_id", *, times=1)` | Increments `component_id.n_clicks` by 1 (`times` times, defaulting `None`/`missing` to `0`), firing callbacks on every click. |
| `reset(*, run_initial=True)` | Clears remembered `SessionState` back to the initial layout on the current page (and optionally re-runs initial callbacks). |

#### Assertion Steps & Matchers

| Step / Helper | What it verifies |
|---|---|
| `expect("id.prop[.nested.0]", expected)` | Asserts that the component prop (or nested dict key / list index) exists and equals `expected` (or passes a `Matcher`). |
| `expect_changed("id.prop", [expected])` | Asserts that `id.prop` actually changed (`before != after`) during the previous action step, and optionally checks its new value. |
| `expect_unchanged("id.prop")` | Asserts that `id.prop` did **not** change during the previous action step (ideal for testing `PreventUpdate` and `no_update`). |
| `expect_present("component_id")` | Asserts that `component_id` is currently mounted on the active page or app shell. |
| `expect_absent("component_id")` | Asserts that `component_id` is **not** mounted on the active page or app shell. |
| `check(predicate, label)` | Asserts an arbitrary `Callable[[Flow], bool]` predicate against the entire `Flow` snapshot, using `label` in error traces. |
| `matches(predicate, label)` | Creates a named `Matcher(predicate, label)` for readable assertions inside `expect(...)` or `expect_changed(...)`. |

#### Direct `Flow` Inspection Methods & Fields

For custom `check(...)` predicates or standard Python `assert` statements, every `Flow` exposes:

- `f.get("id.prop")` / `f.get("id.prop.nested.0")`: Read a prop or nested value (`None` if missing; defaults `n_clicks` to `0`).
- `f.resolve("id.prop[.nested.0]")`: Returns `(found: bool, value: JsonValue)` so you can distinguish a missing target from an explicit `None`.
- `f.props()`: Returns `{component_id: props_dict}` for the active page + app shell, overlaid with current `SessionState`.
- `f.has_component("component_id")`: Returns whether the component is currently mounted.
- `f.path`, `f.state`, `f.last_changes`, `f.last_not_run`, `f.history` (`tuple[StepRecord, ...]`).

### Deep Nested Dot-Path Assertions

`expect(...)` and `Flow.get(...)` walk arbitrarily deep through JSON objects and list indices (such as Plotly `figure` payloads, `dcc.Store` dicts, or table `data` rows) using dot-separated paths:

```python
(
    dash_flow("examples.app:app")
    | goto("/data")
    | expect("data-graph.figure.layout.title", "Revenue growth (%)")
    | expect("data-graph.figure.data.0.name", "Widget Co")
    | expect("data-graph.figure.data.0.y.0", 12.0)
    | expect(
        "data-graph.figure.data",
        matches(lambda traces: isinstance(traces, list) and len(traces) == 3, "3 traces"),
    )
)
```

### Verifying Dynamic UI, `PreventUpdate`, and Partial `no_update`

Real Dash apps frequently mount new components dynamically via `Output(..., "children")`, abort updates with `raise PreventUpdate`, or update only a subset of outputs with `dash.no_update`. The DSL verifies every part of that lifecycle:

```python
import dash
from dash import Input, Output, dcc, html, no_update
from dash.exceptions import PreventUpdate
from dash_flow.testing import (
    DashFlowFactory,
    check,
    click,
    expect,
    expect_absent,
    expect_changed,
    expect_present,
    expect_unchanged,
)


def test_dynamic_children_prevent_update_and_no_update(dash_flow: DashFlowFactory) -> None:
    app = dash.Dash("workflow", suppress_callback_exceptions=True)
    app.layout = html.Div(
        [
            dcc.Input(id="query", value=""),
            html.Button("Search", id="search-btn", n_clicks=0),
            html.Div("idle", id="status"),
            html.Div(id="results-slot"),
        ]
    )

    @app.callback(
        Output("status", "children"),
        Output("results-slot", "children"),
        Input("search-btn", "n_clicks"),
        prevent_initial_call=True,
    )
    def run_search(n: int) -> tuple[object, object]:
        if n == 2:
            raise PreventUpdate
        if n == 3:
            return "kept-status", no_update
        return f"search:{n}", html.Div(
            [html.Div(f"result-{n}", id="result-card")],
            id="results-box",
        )

    # 1. Click mounts dynamic children and updates status
    step1 = (
        dash_flow(app)
        | expect_absent("results-box")
        | click("search-btn")
        | expect_present("results-box")
        | expect("result-card.children", "result-1")
        | expect_changed("status.children", "search:1")
        | check(lambda f: f.get("status.children") == "search:1", "status matches search:1")
    )

    # 2. PreventUpdate leaves every output untouched
    step2 = (
        step1
        | click("search-btn")
        | expect_unchanged("status.children")
        | expect_unchanged("results-slot.children")
        | expect("result-card.children", "result-1")
    )

    # 3. Partial no_update updates status while preserving existing results
    (
        step2
        | click("search-btn")
        | expect_changed("status.children", "kept-status")
        | expect_unchanged("results-slot.children")
        | expect("result-card.children", "result-1")
    )
```

### Diagnostic Failure Traces (`FlowAssertionError`)

When an assertion step fails, `Flow` raises `FlowAssertionError` (a subclass of both `DashFlowError` and `AssertionError` so pytest displays it cleanly) with the exact failing step, expected vs. actual values, active page path, and a **full numbered trace** of every prior step and callback output:

```text
FlowAssertionError at step 5: expect('counter-output.children', 'Clicks: 99')
  Expected: 'Clicks: 99'
  Actual:   'Clicks: 2'
  Page: /counter
  Trace:
    1. flow('examples.app:app', path='/') -> ok
    2. goto('/counter') -> counter-output.children='Clicks: 0'
    3. click('counter-btn', times=1) -> counter-btn.n_clicks=1, counter-output.children='Clicks: 1'
    4. click('counter-btn', times=1) -> counter-btn.n_clicks=2, counter-output.children='Clicks: 2'
    5. expect('counter-output.children', 'Clicks: 99') -> FAILED
```

For both humans reading CI logs and agents iterating on code, you immediately see *where* the state diverged without re-running under a debugger.

---

## What the State-Simulation Engine Verifies Under the Hood

Whether you run tests with `dash_flow` or drive the app from the CLI, the core engine faithfully models Dash's client/server loop:

1. **Real Dash endpoints**: Sends real requests to `/_dash-layout`, `/_dash-dependencies`, and `/_dash-update-component` (via Flask's `test_client()` in-process or `urllib` over HTTP).
2. **Cascading callbacks & `ctx.triggered_id`**: When setting `A` updates `B`, any callback listening to `B` runs automatically with exact `changedPropIds` (so `dash.ctx.triggered_id` sees `B`, not `A`).
3. **Infinite loop protection**: Cascading propagation stops and raises `CallbackCycleError` when cascades exceed `max_cascade_steps` (defaults to `50`, configurable via `DASH_FLOW_MAX_CASCADE_STEPS` or `[tool.dash-flow]`).
4. **`prevent_initial_call` semantics**: On initial load, `goto(...)`, and `reset()`, callbacks with `prevent_initial_call=False` whose inputs live on the active page run automatically (along with their cascades), while `prevent_initial_call=True` callbacks are skipped.
5. **`PreventUpdate` vs. `no_update` vs. `None`**:
   - HTTP `204` (`PreventUpdate`) aborts downstream cascades and keeps prior state intact.
   - `dash.no_update` omits individual properties from the response so they stay unchanged, while an explicit `None` updates the property and triggers downstream callbacks.
6. **Dynamic `children` & pattern matching (`MATCH`, `ALL`, `ALLSMALLER`)**: When a callback writes `children` (text, a component dict, or a list of components), `overlay_tree(...)` and the propagation engine mount/unmount child components in session state so snapshots, lookups, clicks, and `MATCH` / `ALL` / `ALLSMALLER` wildcard callbacks resolve against the active DOM tree automatically.
7. **`allow_duplicate=True` & default props**: Strips Dash's `@hash` duplicate-output suffixes cleanly, resolves exact output IDs first before substring matching, and fills missing `n_clicks` props with `0` so agents and tests never have to guess starting click counts.

---

## The `dash-flow` (`dflow`) CLI

### Target Resolution

By default, `dash-flow` imports `app` from `./app.py` (or uses `DASH_FLOW_APP` / `[tool.dash-flow].app`). You can target any app on the CLI (flags accepted either before or after the subcommand):

```sh
dash-flow snapshot --path /data --app examples.app:app      # Module path:variable
dflow snapshot --path /data --app path/to/app.py:app        # File path:variable (using `dflow` alias)
dflow snapshot --path /counter --url http://localhost:8050
```

Or configure `DASH_FLOW_APP` / `DASH_FLOW_URL` in your environment (or `[tool.dash-flow]` in `pyproject.toml`) so flags can be omitted:

```sh
export DASH_FLOW_URL=http://localhost:8050
dflow snapshot --path /counter
```

> Note: `--app` and `--url` cannot be passed together on the CLI (`ParseError`). Passing `--app` on the CLI overrides a configured `DASH_FLOW_URL`.

---

## Execution Modes

### 1. In-Process Mode (Default)

When no daemon is running and `--url` / `DASH_FLOW_URL` is unset, `dash-flow` imports the app in-process, runs the command against `app.server.test_client()`, prints JSON, and exits. Each invocation is stateless and starts from the layout's initial defaults. On stderr, `dash-flow` prints a one-line notice (`dash-flow: no daemon for ...; running in-process (dash-flow serve to start one)`), leaving `stdout` pure JSON (pass `-q`/`--quiet` to suppress notices).

### 2. Stateful Daemon Mode (`dash-flow serve`)

In-process calls are stateless. Start a background daemon with `dash-flow serve` to keep the app up and maintain a **session** (`SessionState`)—the client-side `id.prop` state a browser tab would hold:

```sh
dash-flow serve --app examples.app:app              # Start daemon (idempotent)
dash-flow set counter-btn.n_clicks=1                # Auto-attaches; updates session state
dash-flow snapshot --path /counter                  # Reflects remembered state ("Clicks: 1")
dash-flow invoke --output counter-output.children   # Uses remembered input values
dash-flow session                                   # Show remembered overrides as JSON
# {"counter-btn.n_clicks": 1, "counter-output.children": "Clicks: 1"}
dash-flow session reset                             # Reset session back to initial layout
dash-flow serve --status                            # JSON with pid, port, started_at, fingerprint
dash-flow serve --stop                              # Shut down the daemon cleanly
```

Key daemon behaviors:
- **Zero extra flags**: Every `dash-flow` command (except `serve` itself) automatically detects and connects to the daemon for that app spec. If the daemon dies, commands seamlessly fall back to in-process execution.
- **Automatic source reload on edit**: Whenever you edit app source files, the daemon reloads the app in place, resets the session, and prints `dash-flow: app source changed; daemon reloaded and reset the session` on `stderr`. You never get stale answers or need to restart manually.
- **Session recording rules**:
  - `dash-flow set`: records both the input change and all resulting callback outputs (including cascading outputs and dynamic children).
  - `dash-flow invoke --set ...`: records only the explicit `--set` input values.
  - `dash-flow explore`: records nothing (safe read-only sweep across options).
- **Isolated per-app state**: Socket/PID metadata and logs live in `$XDG_RUNTIME_DIR/dash-flow/` (or `<tempdir>/dash-flow-<uid>/`), keyed by app spec, so multiple apps can be served concurrently.

### 3. Attach Mode (`--url` / `DASH_FLOW_URL`)

Point `--url` (or `DASH_FLOW_URL`) at any already-running Dash server (`python app.py`, Gunicorn, Docker container, etc.) and `dash-flow` speaks to it over HTTP:

```sh
python examples/app.py &
export DASH_FLOW_URL=http://localhost:8050
dflow snapshot --path /counter
dflow set data-dropdown.value=margin
dflow explore data-dropdown.value
```

In attach mode, page paths are discovered by crawling `href` links across layouts. Because a running Dash server does not expose Python's `dash.page_registry`, `dash-flow pages` and `dash-flow health` require `--app` (in-process/daemon).

---

## Configuration (`pyproject.toml` & Environment Variables)

`dash-flow` loads configuration with clear precedence:

**CLI flags > `DASH_FLOW_*` environment variables > `[tool.dash-flow]` in `pyproject.toml` > defaults**

Example `pyproject.toml`:

```toml
[tool.dash-flow]
app = "examples.app:app"
max_cascade_steps = 50
http_timeout = 30.0
daemon_startup_timeout = 15.0
daemon_call_timeout = 300.0
quiet = false
health_strict = false
compact = false
```

| Setting (`[tool.dash-flow]`) | Environment Variable | Default | Description |
|---|---|---|---|
| `app` | `DASH_FLOW_APP` | `./app.py:app` | Default app module/file spec (`pkg.mod:app` or `path/to/app.py:app`). Also used by zero-arg `dash_flow()`. |
| `url` | `DASH_FLOW_URL` | `None` | Default running server URL for attach mode. |
| `max_cascade_steps` | `DASH_FLOW_MAX_CASCADE_STEPS` | `50` | Maximum cascading callback steps before raising `CallbackCycleError` (`>= 1`). |
| `http_timeout` | `DASH_FLOW_HTTP_TIMEOUT` | `30.0` | HTTP request timeout in seconds for attach mode (`> 0`). |
| `daemon_startup_timeout` | `DASH_FLOW_DAEMON_STARTUP_TIMEOUT` | `15.0` | Seconds `dash-flow serve` waits for the daemon to become ready (`> 0`). |
| `daemon_call_timeout` | `DASH_FLOW_DAEMON_CALL_TIMEOUT` | `300.0` | Seconds a CLI call waits for a daemon response (`> 0`). |
| `quiet` | `DASH_FLOW_QUIET` | `false` | Suppress informational notices on `stderr` (errors are still printed). |
| `health_strict` | `DASH_FLOW_HEALTH_STRICT` | `false` | Treat `health` warnings as failures (`"ok": false`, exit `1`). |
| `compact` | `DASH_FLOW_COMPACT` | `false` | Emit single-line compact JSON instead of indented JSON. |
| — | `XDG_RUNTIME_DIR` | system temp dir | Base directory for daemon runtime state/logs (`$XDG_RUNTIME_DIR/dash-flow/`). |

Invalid config values, malformed `pyproject.toml` syntax, or unknown keys in `[tool.dash-flow]` raise `ConfigError`.

---

## CLI Command Reference & Output Formats

Global flags accepted before or after any subcommand: `--app MODULE:VAR`, `--url URL`, `-q`/`--quiet`, `--compact`.

| Command | Purpose | Works over `--url`? |
|---|---|---|
| `dash-flow pages` | List registered page paths (`["/", ...]`) | No (`--app` only) |
| `dash-flow snapshot` | Render a page's UI tree or flat component table with callback wiring | Yes |
| `dash-flow callbacks` | List every callback's inputs, state, output, known option values, and notes | Yes |
| `dash-flow set ID.PROP=VALUE` | Change one input, run triggered & cascading callbacks, and diff outputs | Yes |
| `dash-flow explore ID.PROP` | Try every known option of an input and collect all outputs | Yes |
| `dash-flow invoke --output OUT` | Run a single callback (optionally with `--set`) and print raw response | Yes |
| `dash-flow health [--strict]` | Run structural integrity checks; exits `1` on `"fail"` (or `"warn"` with `--strict`) | No (`--app` only) |
| `dash-flow session [show\|reset]` | Inspect or clear daemon session state | No (daemon only) |
| `dash-flow serve [--status\|--stop]` | Start, inspect, or stop the background daemon | No (`--app` only) |

### `dash-flow pages`

Returns a sorted JSON array of registered page paths:

```json
[
  "/",
  "/counter",
  "/data"
]
```

### `dash-flow snapshot [--path PATH] [--format tree|flat] [--frontend]`

- **Default (`--format tree`)**: Nested UI tree stripped of noisy props (`style`, `className`, `class_name`, `loading_state`, `persistence`, `key`, `n_clicks_timestamp`, etc.), with `n_clicks` filled in (`0`) and callback wiring attached:
  - `triggers`: `[{"on": "<prop>", "updates": ["<id.prop>", ...]}]`
  - `updated_by`: `[{"prop": "<prop>", "from": ["<id.prop>", ...]}]`

Example (`dash-flow snapshot --path /data --app examples.app:app`):

```json
{
  "type": "Div",
  "children": [
    { "type": "H1", "text": "Data" },
    { "type": "P", "text": "Pick a metric to plot." },
    {
      "type": "Dropdown",
      "id": "data-dropdown",
      "options": ["growth", "margin"],
      "value": "growth",
      "clearable": false,
      "triggers": [
        { "on": "value", "updates": ["data-graph.figure"] }
      ]
    },
    {
      "type": "Graph",
      "id": "data-graph",
      "updated_by": [
        { "prop": "figure", "from": ["data-dropdown.value"] }
      ]
    }
  ]
}
```

- **Flat (`--format flat`)**: One object per component that has a string `id`, classified by `role` (`"input"`, `"output"`, `"input,output"`, `"state"`, or `"static"`), plus `callbacks` and `updated_props`:

```json
[
  {
    "id": "data-dropdown",
    "type": "Dropdown",
    "role": "input",
    "options": ["growth", "margin"],
    "value": "growth",
    "clearable": false,
    "callbacks": ["data-graph.figure"]
  },
  {
    "id": "data-graph",
    "type": "Graph",
    "role": "output",
    "callbacks": ["data-graph.figure"],
    "updated_props": ["figure"]
  }
]
```

- **Frontend (`--frontend`)**: Retains `style`, `className`, and `class_name` props when inspecting or adjusting visual styling.

### `dash-flow callbacks`

Lists every registered callback with `output`, `inputs`, `state`, `input_values` (extracted from component `options`/`values` props), `notes` (e.g., clientside warnings), and `clientside`:

```json
[
  {
    "output": "data-graph.figure",
    "inputs": [{ "id": "data-dropdown", "prop": "value" }],
    "state": [],
    "input_values": {
      "data-dropdown.value": ["growth", "margin"]
    },
    "clientside": false
  },
  {
    "output": "_pages_dummy.children",
    "inputs": [{ "id": "_pages_store", "prop": "data" }],
    "state": [],
    "notes": ["clientside: cannot be run by dash-flow"],
    "clientside": true
  }
]
```

### `dash-flow set ID.PROP=VALUE`

Parses `VALUE` as JSON when valid (`3` -> `3`, `true` -> `True`, `["a","b"]` -> `["a", "b"]`) and falls back to a raw string (`margin` -> `"margin"`). Runs every triggered callback and downstream cascade, then reports what changed (`before` is included for scalar values):

```json
{
  "changed": {
    "data-dropdown.value": { "from": "growth", "to": "margin" }
  },
  "outputs": [
    {
      "output": "data-graph.figure",
      "id": "data-graph",
      "prop": "figure",
      "changed": true,
      "after": {
        "data": ["..."],
        "layout": {
          "title": "Profit margin (%)",
          "legend": { "orientation": "h" },
          "yaxis": { "ticksuffix": "%" }
        }
      }
    }
  ],
  "not_run": []
}
```

### `dash-flow explore ID.PROP`

Reads selectable values from the component's `options` or `values` prop and runs every triggered callback once per option:

```json
[
  {
    "set": { "data-dropdown.value": "growth" },
    "outputs": { "data-graph.figure": { "data-graph": { "figure": { "...": "..." } } } },
    "not_run": []
  },
  {
    "set": { "data-dropdown.value": "margin" },
    "outputs": { "data-graph.figure": { "data-graph": { "figure": { "...": "..." } } } },
    "not_run": []
  }
]
```

If the property has no known options (such as `counter-btn.n_clicks`), `dash-flow explore` exits non-zero with `error: no options known for counter-btn.n_clicks`.

### `dash-flow invoke --output ID.PROP [--set ID.PROP=VALUE ...]`

Runs a specific callback (matching `--output` exactly first, then by substring) using current layout/session values for any unspecified inputs/state, and outputs the raw Dash response:

```sh
dash-flow invoke --output counter-output.children --set counter-btn.n_clicks=3 --app examples.app:app
```

```json
{
  "counter-output": {
    "children": "Clicks: 3"
  }
}
```

### `dash-flow health [--strict]`

Runs 6 structural checks across the app and exits with code **`1`** if any check has `"status": "fail"` (or `"warn"` when `--strict` / `DASH_FLOW_HEALTH_STRICT` is set), making it ideal for pre-commit hooks, agent edit loops, and CI gates:

1. App imports and defines a `layout`
2. Every registered page loads without errors (warns on single-page apps)
3. Every callback `Input`, `State`, and `Output` ID exists on a page (excluding Dash's internal `_pages_*` IDs)
4. No duplicate component IDs exist on any page
5. Every callback input (other than `n_clicks`) has a knowable starting value in the layout
6. Flags any clientside callbacks that `dash-flow` cannot execute headlessly (`warn`)

Example output (`dash-flow health --app examples.app:app`):

```json
{
  "ok": true,
  "checks": [
    { "status": "ok", "message": "app imports and has a layout" },
    { "status": "ok", "message": "3 pages load: /, /counter, /data" },
    { "status": "ok", "message": "every callback input/output id exists on a page" },
    { "status": "ok", "message": "no duplicate ids on a page" },
    { "status": "ok", "message": "every input has a knowable starting value" },
    {
      "status": "warn",
      "message": "clientside callbacks cannot be run by dash-flow: _pages_dummy.children"
    }
  ]
}
```

---

## CLI Piping & Shell Automation (`jq`)

Because `dash-flow` keeps `stdout` strictly valid JSON and sends operational notices/errors to `stderr` (with `-q`/`--quiet` and `--compact` for even cleaner CI logs), it composes cleanly in shell pipelines and CI scripts:

```sh
# 1. Gate a CI build or pre-commit check on app health
dflow -q health --app examples.app:app | jq -e '.ok'

# 2. List all interactive input components on a page
dflow -q snapshot --path /data --format flat --app examples.app:app \
  | jq '[.[] | select(.role == "input") | {id, type, value, options}]'

# 3. Verify every dropdown option produces a figure title and 3 traces
dflow -q explore data-dropdown.value --app examples.app:app \
  | jq '[.[] | {
      option: .set["data-dropdown.value"],
      title: .outputs["data-graph.figure"]["data-graph"].figure.layout.title,
      traces: (.outputs["data-graph.figure"]["data-graph"].figure.data | length)
    }]'

# 4. Assert a callback changed a specific output prop in a shell script
dflow -q set counter-btn.n_clicks=3 --app examples.app:app \
  | jq -e '.outputs[] | select(.id == "counter-output" and .changed == true and .after == "Clicks: 3")'

# 5. Audit callbacks that dash-flow cannot execute headlessly (clientside)
dflow -q callbacks --app examples.app:app \
  | jq '[.[] | select(.notes != null) | {output, notes}]'
```

---

## Why Not Just Use Dash's Raw JSON Directly?

You can—`dash-flow` is built on `/_dash-layout`, `/_dash-dependencies`, and `/_dash-update-component`—but on its own the raw JSON leaves repeated manual work on every inspection or test:

| With raw Dash JSON | With `dash-flow` |
|---|---|
| `/_dash-layout` only returns the app shell on multi-page apps; you must hand-build a `_pages_content` callback POST with `_pages_location` to view a page. | `--path /data` or `goto("/data")` handles navigation automatically. |
| Raw layout JSON includes styles, class names, namespaces, and framework props. | Noise is stripped by default; pass `--frontend` when inspecting `style`/`className` props. |
| Layout JSON does not show which components are inputs, state, or outputs; you must cross-reference `/_dash-dependencies` by hand. | Each component is annotated with `triggers`, `updated_by`, `role`, and `input_values`. |
| Props with default values (such as `n_clicks`) can be omitted from raw layout JSON. | Missing `n_clicks` props are filled in as `0` automatically. |
| `/_dash-update-component` is stateless and executes one callback per POST. | `SessionState` (`dash-flow serve` / `Flow`) remembers prior inputs/outputs, propagates cascades with `changedPropIds`, and mounts dynamic `children`. |
| `/_dash-layout` does not validate cross-page callback IDs, duplicates, or starting values. | `dash-flow health` loads every registered page and verifies component IDs, duplicates, and starting values (exiting `1` on failure). |
| Clientside callbacks cannot be invoked directly over `/_dash-update-component`, and pattern-matching callbacks require resolving mounted wildcard IDs. | Clientside callbacks are flagged up front (`dash-flow callbacks`, `health`, `not_run`); server-side `MATCH`/`ALL`/`ALLSMALLER` wildcards and dict IDs are resolved automatically against mounted components. |

---

## Programmatic Python API & Typed Errors

Beyond the CLI and `dash_flow.testing`, you can embed `dash-flow` directly into custom scripts, dashboards, or verification tools:

```python
from dash_flow import AppSession, load_app, session
from dash_flow.health import has_failures, run_checks
from dash_flow.invoke import apply_set, explore, invoke
from dash_flow.layout import snapshot
from dash_flow.load import attach, from_app

# Load in-process or attach to a running server
app = load_app("examples.app:app")
sess: AppSession = from_app(app)  # or session("examples.app:app") / attach("http://localhost:8050")

# Run health checks programmatically
checks = run_checks(sess)
assert not has_failures(checks)

# Inspect layout & simulate interactions
tree_view = snapshot(sess.page_layout("/data"), sess.dependencies(), fmt="tree")
set_result = apply_set(sess, "data-dropdown.value=margin", path="/data")
all_options = explore(sess, "data-dropdown.value")
```

All expected failures raise typed subclasses of `DashFlowError` from `dash_flow.errors`:

| Exception | Meaning |
|---|---|
| `DashFlowError` | Base exception for all expected `dash-flow` errors |
| `ConfigError` | Invalid configuration in `DASH_FLOW_*` env vars or `[tool.dash-flow]` |
| `AppLoadError` | Failed to locate, import, or reload a Dash app |
| `TransportError` | Failed HTTP/test-client call or non-200 Dash endpoint error |
| `ParseError` | Malformed Dash payload or invalid CLI/prop specification |
| `CallbackNotFoundError` | Requested callback output does not exist or is ambiguous |
| `CallbackNotRunnableError` | Callback cannot be executed headlessly (clientside) |
| `OptionsNotFoundError` | Component property has no selectable `options`/`values` list |
| `DaemonError` | Failed to start, reach, or communicate with the `dash-flow serve` daemon |
| `CallbackCycleError` | Cascading callbacks exceeded `max_cascade_steps` |
| `FlowAssertionError` | A `Flow` assertion step failed (inherits `DashFlowError` and `AssertionError`) |

---

## Known Limitations

- **Clientside callbacks**: JavaScript callbacks (`clientside_function`)—including clientside pattern-matching callbacks—require a JS runtime and cannot be executed by `dash-flow`. They are flagged in `dash-flow callbacks`, `dash-flow health` (`warn`), `not_run`, and `Flow.last_not_run`.
- **`dash.Patch()` partial updates**: Server-side callbacks returning `Patch()` emit frontend patch instructions (`__dash_patch_update`) that are applied in the browser rather than replacing the full prop value in-process; return full `children` lists when testing dynamic mounts in `dash-flow`.
- **Visual / browser-only behavior**: Computed CSS, responsive layout geometry, and custom browser JS require a real browser; use `dash-flow snapshot --frontend` when you need `style`/`className` props.
- **Attach mode (`--url`) metadata**: Because a running Dash server does not expose `dash.page_registry`, `dash-flow pages` and `dash-flow health` require `--app`.
- **Daemon mode OS support**: `dash-flow serve` requires a POSIX system (Linux/macOS); in-process CLI commands, `--url` attach mode, and `dash_flow.testing` work cross-platform.

---

## Development & Contributing

Try `dash-flow` against the multi-page example app in [`examples/app.py`](https://github.com/BuckinghamAJ/dash-flow/blob/main/examples/app.py) (`/` home, `/counter`, `/data`, `/filters`):

```sh
uv sync
uv run dash-flow health --app examples.app:app
uv run dflow snapshot --path /counter --app examples.app:app
```

Before submitting changes, run the full type-check, lint/format, and test suite:

```sh
uv run ty check --no-progress --fix
uv run ruff check --fix . && uv run ruff format --check .
uv run pytest
```

If you intentionally change CLI JSON output formatting, regenerate the golden snapshots in `tests/snapshots/` with:

```sh
DASH_FLOW_UPDATE_SNAPSHOTS=1 uv run pytest tests/test_cli.py
```
