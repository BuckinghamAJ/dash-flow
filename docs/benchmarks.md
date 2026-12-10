# Benchmarks: `dash-flow` vs. Playwright vs. `dash[testing]` (Selenium)

This report measures what `dash-flow` actually buys you in wall-clock speed, memory footprint, heavy-load scaling, and AI agent context efficiency compared to:

1. **`dash-flow` (in-process pytest DSL)** — [`benchmarks/suites/test_dash_flow.py`](../benchmarks/suites/test_dash_flow.py)
2. **Playwright (headless Chromium)** — [`benchmarks/suites/test_playwright.py`](../benchmarks/suites/test_playwright.py)
3. **Dash's official `dash[testing]` (`dash_duo`, Selenium + headless Chromium)** — [`benchmarks/suites/test_dash_duo.py`](../benchmarks/suites/test_dash_duo.py)

![Headline Benchmarks](assets/benchmark_headline.png)

---

## Headline Summary

| Benchmark | `dash-flow` (in-process) | Playwright (Chromium) | `dash[testing]` (`dash_duo` / Selenium) |
|---|---|---|---|
| **Cold start (1 test)** | **2.70 s** (`90.8 MB`) | 5.25 s (`1.9x` slower, `1,205 MB`) | 8.53 s (`3.2x` slower, `1,310 MB`) |
| **Core suite (6 tests)** | **2.91 s** (`90.9 MB`) | 12.41 s (`4.3x` slower, `1,317 MB`) | 45.82 s (`15.8x` slower, `1,418 MB`) |
| **Medium suite (24 tests)** | **4.26 s** (`91.1 MB`) | 38.38 s (`9.0x` slower, `1,363 MB`) | 170.38 s (`40.0x` slower, `1,449 MB`) |
| **Large suite (60 tests)** | **6.73 s** (`91.4 MB`) | 87.26 s (`13.0x` slower, `1,408 MB`) | 422.67 s (`62.8x` slower, `1,471 MB`) |
| **Heavy-load stress (240 tests)** | **17.86 s** (`74.4 ms/test`, `92.8 MB`) | *not run (~5.8 min est.)* | *not run (~28 min est.)* |
| **Dense 500-pt chart (6 updates)** | **2.76 s** (`91.4 MB`) | 22.95 s (`8.3x` slower, `1,357 MB`) | 65.44 s (`23.7x` slower, `1,445 MB`) |
| **AI payload (4 pages total)** | **1,263 est. tokens** (`19.9 ms`, tree) | 104,506 est. tokens (`1,060 ms`, DOM HTML) | — |

Raw machine-readable results live in [`benchmarks/results.json`](../benchmarks/results.json).

---

## Test Environment

| Component | Measured Value |
|---|---|
| **Date (UTC)** | `2026-12-10` |
| **OS / Kernel** | `Linux 7.2.15-4-omarchy (x86_64)` |
| **CPU** | `Intel(R) Xeon(R) CPU E5-1650 v2 @ 3.50GHz` (12 logical cores) |
| **RAM** | `31.3 GB` |
| **Python** | `3.12.16` |
| **Dash** | `4.5.2` |
| **`dash-flow`** | `0.1.0` |
| **Playwright** | `1.65.3` |
| **Selenium** | `4.52.0` |
| **Browser / Driver** | `Chromium 158.0.8127.88` / `ChromeDriver 158.0.8127.88` |

---

## Benchmark Application (`benchmarks/app/`)

Rather than benchmarking a toy counter, all three suites test **OpsPulse**, a 4-page Dash application built specifically for realistic callback and state patterns:

1. **`/` (`overview.py`)**: Initial `prevent_initial_call=False` KPI callback (`kpi-revenue`, `kpi-orders`, `kpi-status`) writing into a shared shell `dcc.Store(id="app-session-store")`.
2. **`/analytics` (`analytics.py`)**: 2-stage cascading callback chain (`analytics-metric` + `analytics-segment` + `analytics-density` -> `analytics-filtered-store` -> `analytics-chart.figure` + `analytics-summary`). Supports both `standard` (12 points × 3 traces) and `dense` (500 points × 3 traces = 1,500 points per update).
3. **`/workflow` (`workflow.py`)**: `State("wf-query", "value")` + `Input("wf-search-btn", "n_clicks")` handling dynamic `children` mounting (`wf-results-list`, `wf-item-1..3`), `PreventUpdate` (`"noop"`), and partial `dash.no_update` (`"partial"`).
4. **`/inventory` (`inventory.py`)**: 25-SKU deterministic table filtered by `inv-warehouse` + `inv-threshold` via `Apply Filter`, plus a `Reset` button branching on `dash.ctx.triggered_id`.

### The 6 Equivalent Workflow Scenarios

Every tool runs the exact same 6 tests (parameterized by `BENCH_SCALE` across distinct regions, metrics, segments, queries, and warehouse/threshold pairs):

1. `test_overview_initial_and_region_switch` — Initial load defaults + region dropdown update + KPI verification.
2. `test_analytics_cascade_and_chart_render` — Multi-page nav + 2-stage `dcc.Store` cascade + 3-trace Plotly figure title/trace count verification.
3. `test_workflow_dynamic_children` — Absent results check, input + button click, dynamically mounted child verification.
4. `test_workflow_prevent_update_and_partial_no_update` — Search -> `PreventUpdate` preserves prior state -> partial `no_update` updates status while preserving dynamic children.
5. `test_inventory_filter_and_reset` — Filter 25-SKU inventory table by warehouse & stock threshold, assert row count, then Reset back to defaults.
6. `test_multipage_navigation_and_shell_store` — Cross-page journey across `/`, `/analytics`, and `/inventory`.

---

## Methodology & Fairness Notes

- **Fresh subprocess isolation**: Every timing measurement invokes `.venv/bin/pytest <suite> -q` in a fresh child process (`benchmarks/run_benchmarks.py`).
- **Process-tree memory (`psutil`)**: Peak RSS is polled every 25 ms across the entire process tree (pytest Python process + Werkzeug/Waitress server + all Chromium renderer/GPU/utility and ChromeDriver child processes).
- **Zero `time.sleep` waits**: Playwright uses auto-retrying `expect(locator).to_have_text(...)` / `to_have_count(...)` assertions; `dash_duo` uses event-driven `wait_for_text_to_equal` / `WebDriverWait`.
- **Playwright uses its fastest idiomatic setup**: In [`benchmarks/suites/conftest.py`](../benchmarks/suites/conftest.py), Playwright reuses a single session-scoped Werkzeug server and a single warm headless Chromium browser, creating a fresh isolated `BrowserContext` + `Page` per test.
- **`dash_duo` uses Dash's official fixture**: `dash[testing]`'s `dash_duo` starts a fresh server and fresh ChromeDriver/Chromium browser per test (the standard lifecycle Dash's built-in harness enforces). That per-test browser launch explains why `dash_duo` scales linearly at ~7.0 s/test while Playwright scales at ~1.45 s/test.

---

## Detailed Results

### 1. Cold Start & Core 6-Test Suite

| Scenario | Tool | Median (s) | Min – Max (s) | Time / Test (ms) | Median Peak RSS (MB) | Slowdown vs. `dash-flow` |
|---|---|---|---|---|---|---|
| Cold start (1 test) | `dash-flow` | **2.70** | 2.52 – 2.87 | 2,696.5 | **90.8** | 1.0x |
| Cold start (1 test) | Playwright | 5.25 | 5.01 – 5.67 | 5,251.5 | 1,205.2 | 1.9x slower (`13.3x` RAM) |
| Cold start (1 test) | `dash_duo` | 8.53 | 8.33 – 8.75 | 8,531.9 | 1,309.8 | 3.2x slower (`14.4x` RAM) |
| Core suite (6 tests) | `dash-flow` | **2.91** | 2.82 – 2.91 | **484.5** | **90.9** | 1.0x |
| Core suite (6 tests) | Playwright | 12.41 | 11.95 – 14.42 | 2,068.0 | 1,316.8 | 4.3x slower (`14.5x` RAM) |
| Core suite (6 tests) | `dash_duo` | 45.82 | 44.64 – 46.06 | 7,635.9 | 1,418.1 | 15.8x slower (`15.6x` RAM) |

For a single test, `dash-flow` pays a ~2.7 s one-time Python/Dash/Plotly import cost. Once imported, each additional workflow test adds only **~65–75 ms**, so running 6 tests takes almost the same wall-clock time as running 1 (`2.91 s` vs. `2.70 s`).

---

### 2. Heavy-Load Scaling (6 -> 24 -> 60 -> 240 Tests)

![Suite Scaling](assets/benchmark_scaling.png)

| Suite Size | `dash-flow` | Playwright (Chromium) | `dash_duo` (Selenium) |
|---|---|---|---|
| **1 test** | **2.70 s** (`90.8 MB`) | 5.25 s (`1,205 MB`) | 8.53 s (`1,310 MB`) |
| **6 tests** | **2.91 s** (`484.5 ms/test`, `90.9 MB`) | 12.41 s (`2,068.0 ms/test`, `1,317 MB`) | 45.82 s (`7,635.9 ms/test`, `1,418 MB`) |
| **24 tests** | **4.26 s** (`177.7 ms/test`, `91.1 MB`) | 38.38 s (`1,599.4 ms/test`, `1,363 MB`) | 170.38 s (`7,099.4 ms/test`, `1,449 MB`) |
| **60 tests** | **6.73 s** (`112.1 ms/test`, `91.4 MB`) | 87.26 s (`1,454.3 ms/test`, `1,408 MB`) | 422.67 s (`7,044.5 ms/test`, `1,471 MB`) |
| **240 tests** | **17.86 s** (`74.4 ms/test`, `92.8 MB`) | *not run (~5.8 min est.)* | *not run (~28 min est.)* |

> **Why browsers were capped at 60 tests:** Both browser suites scaled linearly through 60 tests (`~1.45 s/test` for Playwright, `~7.04 s/test` for `dash_duo`). A single 240-test run would take roughly **5.8 minutes** on Playwright and **28 minutes** on `dash_duo`, so `run_benchmarks.py` caps browser scaling at 60 tests to keep the full harness practical to re-run (it only runs 240 tests on Playwright if its 60-test run finishes in `<= 30 s`).

Key observations:

- **Amortized throughput**: At 60 tests, `dash-flow` is **13.0x faster than Playwright** (`6.73 s` vs. `87.26 s`) and **62.8x faster than `dash_duo`** (`6.73 s` vs. `7m 03s`).
- **240-test stress run**: `dash-flow` completes 240 full multi-page workflow tests in **17.86 s** (`74.4 ms/test`) while holding peak memory nearly flat at **92.8 MB RSS** (only +2 MB above a 1-test run).
- **15–16x lighter CI footprint**: Browser suites consistently consume **1.3–1.47 GB RSS** due to Chromium subprocesses, whereas `dash-flow` stays under **93 MB** at every scale.

---

### 3. Dense Plotly Chart Workload (500 Points × 3 Traces, 6 Updates)

![Dense Chart Workload and Per-Page Payload](assets/benchmark_heavy_payload.png)

Switching `/analytics` to `density="dense"` generates 500 `(x, y)` points across 3 scatter traces (1,500 data points per figure) and updates both the chart and summary 6 times (`benchmarks/suites/test_dense_*.py`):

| Tool | Median Runtime (s) | Time / Update Test (ms) | Median Peak RSS (MB) | Slowdown vs. `dash-flow` |
|---|---|---|---|---|
| **`dash-flow`** | **2.76** | **459.5** | **91.4** | 1.0x |
| **Playwright** | 22.95 | 3,825.1 | 1,357.1 | **8.3x slower** |
| **`dash_duo` (`dash[testing]`)** | 65.44 | 10,905.9 | 1,445.2 | **23.7x slower** |

In the browser, Plotly.js must parse, lay out, and paint 1,500 SVG points on every update; in `dash-flow`, the server-side callback produces the real JSON figure payload and verifies trace counts, point lengths, and titles in **2.76 s** total.

---

### 4. AI Agent Payload Size, Token Cost, and Inspection Latency

When an AI coding agent inspects a Dash page to understand its components and callbacks, payload size and latency directly dictate context window burn and iteration speed.

#### 4-Page Aggregate (`/`, `/analytics`, `/workflow`, `/inventory`)

| Inspection Method | Total Bytes | Total Est. Tokens (`~4 chars/tok`) | Total Latency (ms) | Notes |
|---|---|---|---|---|
| **`dflow snapshot --format flat --compact`** | **3,996 B** (`3.90 KB`) | **999** | **16.08** | Flat component table with `role`, `options`, `callbacks` |
| **`dflow snapshot --format tree --compact`** | **5,053 B** (`4.93 KB`) | **1,263** | **19.92** | Full UI hierarchy + `triggers` / `updated_by` wiring |
| **Raw Dash JSON (`/_dash-layout` + `_pages_content`)** | 11,434 B (`11.17 KB`) | 2,859 | 15.29 | Includes style/class noise; no callback wiring or `n_clicks` defaults |
| **Playwright ARIA snapshot (`aria_snapshot()`)** | 2,588 B (`2.53 KB`) | 646 | 3,352.83 | Compact text, **but drops Dash IDs, `dcc.Store`, options, and callback wiring** (`168x` slower) |
| **Playwright full DOM HTML (`page.content()`)** | 418,030 B (`408.23 KB`) | 104,506 | 1,060.27 | Floods context with React wrappers, `<style>`, and Plotly SVG markup |

#### Per-Page Breakdown

| Page | `dflow` Tree (B / tok / ms) | `dflow` Flat (B / tok / ms) | Raw Dash JSON (B / tok / ms) | Playwright ARIA (B / tok / ms) | Playwright DOM HTML (B / tok / ms) |
|---|---|---|---|---|---|
| **`/`** | 971 B / 243 / 7.08 ms | 810 B / 202 / 5.98 ms | 2,896 B / 724 / 2.34 ms | 455 B / 114 / 272.2 ms | 81,145 B / 20,286 / 189.0 ms |
| **`/analytics`** | 1,242 B / 310 / 3.46 ms | 1,046 B / 262 / 5.06 ms | 2,827 B / 707 / 5.30 ms | 1,138 B / 284 / 2,632.7 ms | 191,148 B / 47,787 / 518.1 ms |
| **`/workflow`** | 720 B / 180 / 2.33 ms | 592 B / 148 / 2.24 ms | 2,247 B / 562 / 4.68 ms | 341 B / 85 / 197.6 ms | 63,861 B / 15,965 / 157.8 ms |
| **`/inventory`** | 2,120 B / 530 / 7.05 ms | 1,548 B / 387 / 2.80 ms | 3,464 B / 866 / 2.97 ms | 654 B / 163 / 250.4 ms | 81,876 B / 20,468 / 195.3 ms |

Compared to `Playwright DOM HTML`, `dflow snapshot` cuts AI context usage by **98.8% (`82.7x` fewer tokens)** and responds **53x faster** (`19.9 ms` vs. `1,060 ms`). Even compared to Dash's own raw layout JSON, `dflow snapshot (tree)` is **55.8% smaller (`2.26x` fewer tokens)** while enriching every component with `triggers`, `updated_by`, and default `n_clicks`.

---

## Scope & Trade-Offs: What `dash-flow` Does Not Replace

`dash-flow` tests Dash's real Flask endpoints (`/_dash-layout`, `/_dash-dependencies`, `/_dash-update-component`) and server-side state propagation without a JavaScript engine. That means:

- **Not tested by `dash-flow` today**:
  - **Clientside JavaScript callbacks** (`clientside_callback` / `clientside_function`) — flagged in `dash-flow callbacks`, `dash-flow health` (`warn`), and `Flow.last_not_run`.
  - **Pattern-matching callbacks** (`MATCH`, `ALL`, `ALLSMALLER`) — surfaced in `callbacks` notes and skipped in `last_not_run`.
  - **Visual & browser-only behavior** — computed CSS, responsive breakpoints, Plotly.js WebGL/canvas rendering, and third-party browser JS quirks.

**Recommended testing pyramid**: Use `dash-flow` for fast, deterministic coverage of all server-side callbacks, multi-page flows, `dcc.Store` cascades, dynamic `children`, and `PreventUpdate`/`no_update` branches, and keep a small targeted Playwright suite solely for clientside JS callbacks and visual layout checks.

---

## Reproducing These Benchmarks

Install the optional `bench` dependency group (Playwright, `dash[testing]`, `psutil`, `matplotlib`) and run the harness + chart generator:

```sh
uv sync --group bench
uv run python -m benchmarks.run_benchmarks
uv run python -m benchmarks.plot_results
```

If Playwright needs its own Chromium download on your machine (when `/usr/bin/chromium` is absent), run `uv run playwright install chromium` first. Plain `uv run pytest` only runs [`tests/`](../tests/) (`testpaths = ["tests"]` in [`pyproject.toml`](../pyproject.toml)), keeping your normal test loop free of browser overhead.
