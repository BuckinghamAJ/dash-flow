# dash-flow

**Headless inspection, stateful interaction, and pipe-driven workflow testing for Plotly Dash apps—built for both humans and AI agents.**

`dash-flow` (alias `dflow`) talks directly to your Dash app's real JSON endpoints (`/_dash-layout`, `/_dash-dependencies`, and `/_dash-update-component`) in-process without launching a browser or Playwright. You get clean, wiring-annotated JSON on the CLI, a hot-reloading stateful daemon for multi-step sessions, an HTTP attach mode for live servers, and a Python pipe DSL (`|`) with an auto-registered `dash_flow` pytest fixture.

---

## Why `dash-flow`?

Calling Dash callbacks directly in Python misses layout wiring, `State` lookups, `prevent_initial_call`, cascades, and dynamic children; spinning up Playwright is slow, flaky, and floods AI context windows with DOM noise.

`dash-flow` hits Dash's real Flask endpoints in-process (or over HTTP)—giving you deterministic CLI JSON, a hot-reloading daemon, and a pipe-driven (`|`) pytest DSL with zero browser.

---

## Benchmarks

Benchmarked against a 5-page Dash app ([`benchmarks/app/`](https://github.com/BuckinghamAJ/dash-flow/blob/main/benchmarks/app/app.py)) with `dcc.Store` cascades, dynamic `children`, `PreventUpdate`/`no_update`, a 25-SKU filter table, pattern-matching alert rules (`MATCH`, `ALL`, `ALLSMALLER`), and a 500-point × 3-trace Plotly figure (Linux x86_64, Python 3.12, Dash 4.5.2, Chromium 158):

![dash-flow vs Playwright vs Dash Selenium benchmarks](https://raw.githubusercontent.com/BuckinghamAJ/dash-flow/main/docs/assets/benchmark_headline.png)

![dash-flow suite scaling vs Playwright vs dash_duo](https://raw.githubusercontent.com/BuckinghamAJ/dash-flow/main/docs/assets/benchmark_scaling.png)

| Workload | `dash-flow` (in-process) | Playwright (Chromium) | `dash[testing]` (`dash_duo` / Selenium) |
|---|---|---|---|
| **Core 6-test workflow suite** | **3.01 s** (`91.7 MB` RSS) | 13.29 s (**4.4x slower**, `1,316 MB`) | 46.58 s (**15.5x slower**, `1,422 MB`) |
| **60-test scaled suite** | **3.27 s** (`92.4 MB` RSS) | 84.97 s (**26.0x slower**, `1,389 MB`) | 420.84 s (**128.8x slower**, `1,465 MB`) |
| **240-test heavy-load stress** | **6.79 s** (`28.3 ms/test`, `93.7 MB`) | *not run (~5.7 min est.)* | *not run (~28 min est.)* |
| **Pattern-matching suite (6 tests)** | **2.79 s** (`91.9 MB` RSS) | 12.79 s (**4.6x slower**, `1,267 MB`) | 86.37 s (**31.0x slower**, `1,358 MB`) |
| **Pattern-matching stress (60 tests)** | **7.20 s** (`119.9 ms/test`, `92.8 MB`) | *not run (~2.1 min est.)* | *not run (~14.4 min est.)* |
| **Dense 500-pt chart (6 updates)** | **2.45 s** (`92.0 MB` RSS) | 22.26 s (**9.1x slower**, `1,346 MB`) | 64.86 s (**26.5x slower**, `1,429 MB`) |
| **AI agent inspection (5 pages)** | **2,469 est. tokens** (`7.55 ms`, `dflow snapshot`) | 126,346 est. tokens (`1,206 ms`, DOM HTML) | — |

See **[`docs/benchmarks.md`](https://github.com/BuckinghamAJ/dash-flow/blob/main/docs/benchmarks.md)** for methodology, scaling curves, and reproduction commands (`uv sync --group bench`).

---

## Install & Quick Start

Requires Python 3.12+ (`dash>=3.0.0`, `pydantic>=2.10.0`).

```sh
uv add python-dash-flow
# or: pip install python-dash-flow
```

Once installed, the Python package is `dash_flow`, the pytest fixture is `dash_flow` (auto-registered via `pytest11`), and both `dash-flow` and `dflow` are installed as CLI commands.

### CLI quick start

```sh
dash-flow health --app examples.app:app
dflow snapshot --path /data --app examples.app:app
dflow set data-dropdown.value=margin --app examples.app:app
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

Also includes an AI agent skill at **[`skills/dash-flow/SKILL.md`](https://github.com/BuckinghamAJ/dash-flow/blob/main/skills/dash-flow/SKILL.md)**.

---

## Workflow Testing with the Pipe DSL (`dash_flow.testing`)

### Entry Points

```python
dash_flow(app)  # In-process dash.Dash instance
dash_flow("examples.app:app")  # Module target ("pkg.mod:var" or "path/to/app.py:var")
dash_flow(app_client)  # Existing AppClient
dash_flow(url="http://localhost:8050")  # Live Dash server over HTTP
dash_flow()  # Configured target from DASH_FLOW_APP/URL or [tool.dash-flow]
```

Options: `path="/"` (initial page path) and `run_initial=True` (execute `prevent_initial_call=False` callbacks on mount, `goto(...)`, and `reset()`). Outside pytest, import `flow` from `dash_flow.testing`.

### The Power of Piping (`|`) & Custom Reusable Steps

Every pipe step has the exact signature:

```python
type Step = Callable[[Flow], Flow]
```

Because `Flow.__or__` simply calls `step(self)`, **any plain Python function taking a `Flow` and returning a `Flow` plugs directly into `|`**—no base classes, plugins, or wrappers needed. You can compose domain-specific journeys out of small steps and reuse them across your test suite:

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

### Zero-Cost Immutable Branching

Piping `flow | step` never mutates `flow`; it returns a brand-new `Flow` snapshot so tests can branch freely from shared intermediate states:

```python
from dash_flow.testing import DashFlowFactory, Flow, click, expect, goto, reset


def test_counter_and_branching(dash_flow: DashFlowFactory) -> None:
    base = dash_flow("examples.app:app") | goto("/counter") | click("counter-btn")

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

### Steps, Matchers & `Flow` Inspection

| Step / Helper | What it does |
|---|---|
| `goto(path, *, run_initial=True)` | Navigate to `path` and optionally run initial callbacks + cascades. |
| `set_prop("id.prop", value)` | Set `id.prop`, run triggered callbacks + cascades, and record `SessionState`. |
| `click("component_id", *, times=1)` | Increment `component_id.n_clicks` by 1 (`times` times), firing callbacks each click. |
| `reset(*, run_initial=True)` | Clear `SessionState` back to initial layout on the current page. |
| `expect("id.prop[.nested.0]", expected)` | Assert prop (or nested dict key / list index) equals `expected` or passes a `Matcher`. |
| `expect_changed("id.prop", [expected])` | Assert `id.prop` changed during the last action step (and optionally its value). |
| `expect_unchanged("id.prop")` | Assert `id.prop` did **not** change (useful for `PreventUpdate` / `no_update`). |
| `expect_present("component_id")` / `expect_absent(...)` | Assert component presence on the active page or shell. |
| `check(predicate, label)` | Assert `Callable[[Flow], bool]` against the `Flow`. |
| `matches(predicate, label)` | Named `Matcher` for `expect(...)` / `expect_changed(...)`. |

On `Flow`: `f.get(prop_path)`, `f.resolve(prop_path) -> (found, value)`, `f.props()`, `f.has_component(id)`, `f.path`, `f.state`, `f.last_changes`, `f.skipped_client_callbacks`, `f.history`.

### Deep Nested Dot-Path Assertions & `FlowAssertionError` Trace

`expect(...)` and `Flow.get(...)` walk arbitrarily deep through JSON dicts and list indices (such as Plotly figures or `dcc.Store` payloads):

```python
(
    dash_flow("examples.app:app")
    | goto("/data")
    | expect("data-graph.figure.layout.title", "Revenue growth (%)")
    | expect("data-graph.figure.data.0.name", "Widget Co")
    | expect("data-graph.figure.data.0.y.0", 12.0)
)
```

Failed assertions raise `FlowAssertionError` (subclass of `DashFlowError` and `AssertionError`) with expected vs. actual values, active page, and the full numbered trace:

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

### State-Simulation Engine Guarantees

- Sends real requests to `/_dash-layout`, `/_dash-dependencies`, and `/_dash-update-component` (in-process via Flask `test_client()` or `urllib` over HTTP).
- Propagates cascading callbacks with exact `changedPropIds` (`ctx.triggered_id`), stopping with `CallbackCycleError` after `max_cascade_steps` (default `50`).
- Respects `prevent_initial_call`, HTTP `204` (`PreventUpdate`), partial `dash.no_update` vs. explicit `None`, `@hash` `allow_duplicate=True` outputs, dynamic `children` mounting/unmounting, and server-side `MATCH` / `ALL` / `ALLSMALLER` pattern matching.

---

## CLI, Execution Modes & Configuration

Global CLI flags (accepted before or after any subcommand): `--app MODULE:VAR`, `--url URL`, `-q`/`--quiet`, `--compact`.

| Command | Purpose | Works over `--url`? |
|---|---|---|
| `dash-flow pages` | List registered page paths | No (`--app` only) |
| `dash-flow snapshot [--path PATH] [--frontend]` | Render page UI tree with `triggers` and `updated_by` | Yes |
| `dash-flow callbacks` | List callbacks, inputs, state, `input_values`, and notes | Yes |
| `dash-flow set ID.PROP=VALUE` | Change one input, run cascades, diff outputs | Yes |
| `dash-flow explore ID.PROP` | Sweep every option of an input and collect outputs | Yes |
| `dash-flow invoke --output OUT [--set ID.PROP=VALUE ...]` | Run one callback and print raw response | Yes |
| `dash-flow health [--strict]` | Structural checks; exits `1` on `"fail"` (or `"warn"` with `--strict`) | No (`--app` only) |
| `dash-flow session [show\|reset]` | Inspect or reset daemon `SessionState` | No (daemon only) |
| `dash-flow serve [--status\|--stop]` | Manage the warm background daemon (POSIX only) | No (`--app` only) |

### Execution Modes

1. **In-Process (default)**: Imports `--app` (or `DASH_FLOW_APP` / `[tool.dash-flow].app` / `./app.py`), hits `app.server.test_client()`, prints JSON to `stdout`, and exits.
2. **Stateful Daemon (`dash-flow serve`)**: Keeps one warm `AppClient` and `SessionState` across commands, auto-reloading when app `.py` files change. Commands auto-attach; if a running daemon drops its connection, commands fail loudly with `DaemonError`.
3. **Attach Mode (`--url` / `DASH_FLOW_URL`)**: Talks to an already-running Dash server over HTTP, discovering pages by crawling `href` links.

### Configuration (`pyproject.toml` & Environment Variables)

Precedence: **CLI flags > `DASH_FLOW_*` env vars > `[tool.dash-flow]` in `pyproject.toml` > defaults**.

| Setting (`[tool.dash-flow]`) | Env Var | Default | Description |
|---|---|---|---|
| `app` | `DASH_FLOW_APP` | `./app.py:app` | Default app module or file target |
| `url` | `DASH_FLOW_URL` | `None` | Default running server URL |
| `max_cascade_steps` | `DASH_FLOW_MAX_CASCADE_STEPS` | `50` | Cascade loop limit before `CallbackCycleError` (`>= 1`) |
| — | `XDG_RUNTIME_DIR` | system temp dir | Runtime dir for daemon state/logs |

Invalid values or unknown keys in `[tool.dash-flow]` raise `ConfigError`.

---

## Programmatic Python API & Typed Errors

```python
from dash_flow import AppClient, connect_url, from_app, load_app, open_client
from dash_flow.engine import apply_change, explore, invoke
from dash_flow.inspect import has_failures, run_checks
from dash_flow.layout import fill_n_clicks, snapshot

client: AppClient = open_client(
    "examples.app:app"
)  # or from_app(app) / connect_url("http://localhost:8050")
assert not has_failures(run_checks(client))

callbacks = client.callbacks()
tree = snapshot(fill_n_clicks(client.page_layout("/data"), callbacks), callbacks)
set_result = apply_change(client, "data-dropdown.value=margin", path="/data")
all_options = explore(client, "data-dropdown.value")
```

All expected failures raise a subclass of `DashFlowError` from `dash_flow.errors`:
`ConfigError`, `AppLoadError`, `TransportError`, `ParseError`, `CallbackNotFoundError`, `CallbackNotRunnableError`, `OptionsNotFoundError`, `DaemonError`, `CallbackCycleError`, `FlowAssertionError`.

---

## Known Limitations

- **Clientside callbacks**: JS callbacks (`clientside_function`) require a browser runtime and are flagged in `callbacks`, `health`, `skipped_client_callbacks`, and `Flow.skipped_client_callbacks`.
- **`dash.Patch()`**: Partial patch instructions apply in the browser rather than replacing full prop values in-process.
- **Visual / browser-only behavior**: Computed CSS and browser JS require a real browser; pass `--frontend` to `snapshot` to keep `style`/`className` props.
- **Attach mode (`--url`)**: `pages` and `health` require `--app` (Dash servers do not expose `dash.page_registry`).
- **Daemon mode**: `dash-flow serve` requires POSIX (Linux/macOS).

---

## Development

```sh
uv sync
uv run ty check --no-progress --fix
uv run ruff check --fix . && uv run ruff format --check .
uv run pytest
```
