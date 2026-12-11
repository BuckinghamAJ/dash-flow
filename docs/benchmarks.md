# Benchmarks: `dash-flow` vs. Playwright vs. `dash[testing]` (Selenium)

This report measures what `dash-flow` actually buys you in wall-clock speed, memory footprint, heavy-load scaling, pattern-matching (`MATCH`, `ALL`, `ALLSMALLER`) throughput, and AI agent context efficiency compared to:

1. **`dash-flow` (in-process pytest DSL)** — [`benchmarks/suites/test_dash_flow.py`](../benchmarks/suites/test_dash_flow.py)
2. **Playwright (headless Chromium)** — [`benchmarks/suites/test_playwright.py`](../benchmarks/suites/test_playwright.py)
3. **Dash's official `dash[testing]` (`dash_duo`, Selenium + headless Chromium)** — [`benchmarks/suites/test_dash_duo.py`](../benchmarks/suites/test_dash_duo.py)

![Headline Benchmarks](assets/benchmark_headline.png)

---

## Headline Summary

| Benchmark | `dash-flow` (in-process) | Playwright (Chromium) | `dash[testing]` (`dash_duo` / Selenium) |
|---|---|---|---|
| **Cold start (1 test)** | **2.87 s** (`91.6 MB`) | 5.49 s (`1.9x` slower, `1,200 MB`) | 8.97 s (`3.1x` slower, `1,328 MB`) |
| **Core suite (6 tests)** | **3.01 s** (`91.7 MB`) | 13.29 s (`4.4x` slower, `1,316 MB`) | 46.58 s (`15.5x` slower, `1,422 MB`) |
| **Medium suite (24 tests)** | **2.79 s** (`92.0 MB`) | 36.70 s (`13.2x` slower, `1,370 MB`) | 170.64 s (`61.2x` slower, `1,446 MB`) |
| **Large suite (60 tests)** | **3.27 s** (`92.4 MB`) | 84.97 s (`26.0x` slower, `1,389 MB`) | 420.84 s (`128.8x` slower, `1,465 MB`) |
| **Heavy-load stress (240 tests)** | **6.79 s** (`28.3 ms/test`, `93.7 MB`) | *not run (~5.7 min est.)* | *not run (~28 min est.)* |
| **Dense 500-pt chart (6 updates)** | **2.45 s** (`92.0 MB`) | 22.26 s (`9.1x` slower, `1,346 MB`) | 64.86 s (`26.5x` slower, `1,429 MB`) |
| **Pattern-matching suite (6 tests)** | **2.79 s** (`91.9 MB`) | 12.79 s (`4.6x` slower, `1,267 MB`) | 86.37 s (`31.0x` slower, `1,358 MB`) |
| **Pattern-matching stress (60 tests)** | **7.20 s** (`119.9 ms/test`, `92.8 MB`) | *not run (~2.1 min est.)* | *not run (~14.4 min est.)* |
| **AI payload (5 pages total)** | **2,469 est. tokens** (`7.55 ms`, tree) | 126,346 est. tokens (`1,206 ms`, DOM HTML) | — |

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
| **`dash-flow`** | `0.3.0` |
| **Playwright** | `1.65.3` |
| **Selenium** | `4.52.0` |
| **Browser / Driver** | `Chromium 158.0.8127.88` / `ChromeDriver 158.0.8127.88` |

---

## Benchmark Application (`benchmarks/app/`)

Rather than benchmarking a toy counter, all three suites test **OpsPulse**, a 5-page Dash application built specifically for realistic callback, pattern-matching, and state propagation patterns:

1. **`/` (`overview.py`)**: Initial `prevent_initial_call=False` KPI callback (`kpi-revenue`, `kpi-orders`, `kpi-status`) writing into a shared shell `dcc.Store(id="app-session-store")`.
2. **`/analytics` (`analytics.py`)**: 2-stage cascading callback chain (`analytics-metric` + `analytics-segment` + `analytics-density` -> `analytics-filtered-store` -> `analytics-chart.figure` + `analytics-summary`). Supports both `standard` (12 points × 3 traces) and `dense` (500 points × 3 traces = 1,500 points per update).
3. **`/workflow` (`workflow.py`)**: `State("wf-query", "value")` + `Input("wf-search-btn", "n_clicks")` handling dynamic `children` mounting (`wf-results-list`, `wf-item-1..3`), `PreventUpdate` (`"noop"`), and partial `dash.no_update` (`"partial"`).
4. **`/inventory` (`inventory.py`)**: 25-SKU deterministic table filtered by `inv-warehouse` + `inv-threshold` via `Apply Filter`, plus a `Reset` button branching on `dash.ctx.triggered_id`.
5. **`/filters` (`filters.py`)**: Dynamic pattern-matching alert rules combining `MATCH` (per-row label & prior-values cascade), `ALLSMALLER` (upstream rule values feeding downstream rows), `ALL` (live rule summary + batch `Reset Rules` output fan-out), and dynamic dict-ID row mounting/unmounting (`Add Rule` / `Remove Rule`).

### The 6 Core Workflow Scenarios

Every tool runs the exact same 6 core tests (parameterized by `BENCH_SCALE` across distinct regions, metrics, segments, queries, and warehouse/threshold pairs):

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
- **`dash_duo` uses Dash's official fixture**: `dash[testing]`'s `dash_duo` starts a fresh server and fresh ChromeDriver/Chromium browser per test (the standard lifecycle Dash's built-in harness enforces). That per-test browser launch explains why `dash_duo` scales linearly at ~7.0 s/test while Playwright scales at ~1.42 s/test.

---

## Detailed Results

### 1. Cold Start & Core 6-Test Suite

| Scenario | Tool | Median (s) | Min – Max (s) | Time / Test (ms) | Median Peak RSS (MB) | Slowdown vs. `dash-flow` |
|---|---|---|---|---|---|---|
| Cold start (1 test) | `dash-flow` | **2.87** | 2.53 – 2.90 | 2,868.7 | **91.6** | 1.0x |
| Cold start (1 test) | Playwright | 5.49 | 5.49 – 5.58 | 5,489.7 | 1,200.4 | 1.9x slower (`13.1x` RAM) |
| Cold start (1 test) | `dash_duo` | 8.97 | 8.77 – 9.18 | 8,974.6 | 1,328.5 | 3.1x slower (`14.5x` RAM) |
| Core suite (6 tests) | `dash-flow` | **3.01** | 2.92 – 3.14 | **501.0** | **91.7** | 1.0x |
| Core suite (6 tests) | Playwright | 13.29 | 13.22 – 13.36 | 2,215.7 | 1,316.1 | 4.4x slower (`14.3x` RAM) |
| Core suite (6 tests) | `dash_duo` | 46.58 | 45.09 – 47.39 | 7,763.4 | 1,422.3 | 15.5x slower (`15.5x` RAM) |

For a single test, `dash-flow` pays a ~2.5–2.9 s one-time Python/Dash/Plotly import cost. Once imported, each additional workflow test adds only **~15–20 ms**, so running 6 tests takes almost the same wall-clock time as running 1 (`3.01 s` vs. `2.87 s`).

---

### 2. Heavy-Load Scaling (6 -> 24 -> 60 -> 240 Tests)

![Suite Scaling](assets/benchmark_scaling.png)

| Suite Size | `dash-flow` | Playwright (Chromium) | `dash_duo` (Selenium) |
|---|---|---|---|
| **1 test** | **2.87 s** (`91.6 MB`) | 5.49 s (`1,200 MB`) | 8.97 s (`1,328 MB`) |
| **6 tests** | **3.01 s** (`501.0 ms/test`, `91.7 MB`) | 13.29 s (`2,215.7 ms/test`, `1,316 MB`) | 46.58 s (`7,763.4 ms/test`, `1,422 MB`) |
| **24 tests** | **2.79 s** (`116.2 ms/test`, `92.0 MB`) | 36.70 s (`1,529.3 ms/test`, `1,370 MB`) | 170.64 s (`7,110.1 ms/test`, `1,446 MB`) |
| **60 tests** | **3.27 s** (`54.5 ms/test`, `92.4 MB`) | 84.97 s (`1,416.2 ms/test`, `1,389 MB`) | 420.84 s (`7,014.0 ms/test`, `1,465 MB`) |
| **240 tests** | **6.79 s** (`28.3 ms/test`, `93.7 MB`) | *not run (~5.7 min est.)* | *not run (~28 min est.)* |

> **Why browsers were capped at 60 tests:** Both browser suites scaled linearly through 60 tests (`~1.42 s/test` for Playwright, `~7.01 s/test` for `dash_duo`). A single 240-test run would take roughly **5.7 minutes** on Playwright and **28 minutes** on `dash_duo`, so `run_benchmarks.py` caps browser scaling at 60 tests to keep the full harness practical to re-run (it only runs 240 tests on Playwright if its 60-test run finishes in `<= 30 s`).

Key observations:

- **Amortized throughput**: At 60 tests, `dash-flow` is **26.0x faster than Playwright** (`3.27 s` vs. `84.97 s`) and **128.8x faster than `dash_duo`** (`3.27 s` vs. `7m 01s`).
- **240-test stress run**: `dash-flow` completes 240 full multi-page workflow tests in **6.79 s** (`28.3 ms/test`) while holding peak memory nearly flat at **93.7 MB RSS** (only +2.1 MB above a 1-test run).
- **15–16x lighter CI footprint**: Browser suites consistently consume **1.3–1.47 GB RSS** due to Chromium subprocesses, whereas `dash-flow` stays under **94 MB** at every scale.

---

### 3. Pattern-Matching Workload (`MATCH`, `ALL`, `ALLSMALLER`, Dynamic Mount/Unmount)

![Pattern-Matching Benchmark and /filters Payload](assets/benchmark_pattern_matching.png)

On `/filters`, each test exercises the full pattern-matching lifecycle across 6 stages (`test_pattern_*.py`):

1. Initial page load verifying `MATCH` labels, `ALLSMALLER` prior-value cascades across rows `0..2`, and `ALL` summary (`Rules (3): 0=na, 1=eu, 2=apac`).
2. Changing row `0`'s dict-ID dropdown (`{"index":0,"type":"pm-region"}`), verifying `MATCH` updates row `0`, `ALLSMALLER` cascades to rows `1` and `2`, and `ALL` updates `#pm-summary`.
3. Clicking `Add Rule` to dynamically mount row `3` (`{"index":3,"type":"pm-row"}`), verifying its initial `MATCH` label and `ALLSMALLER` history (`prior: <r0>, eu, apac`).
4. Changing row `1`'s dict-ID dropdown and verifying downstream `ALLSMALLER` propagation to dynamically mounted row `3`.
5. Clicking `Reset Rules` (`Output({"type": "pm-region", "index": ALL}, "value")`) to batch-reset all 4 rows and cascade updates to every `MATCH` and `ALLSMALLER` output.
6. Clicking `Remove Rule` to unmount row `3` and verifying `ALL` shrinks back to 3 rules.

| Scenario | Tool | Median (s) | Time / Test (ms) | Median Peak RSS (MB) | Slowdown vs. `dash-flow` |
|---|---|---|---|---|---|
| **Pattern-matching (6 tests)** | **`dash-flow`** | **2.79** | **464.6** | **91.9** | 1.0x |
| **Pattern-matching (6 tests)** | **Playwright** | 12.79 | 2,132.4 | 1,266.5 | **4.6x slower** (`13.8x` RAM) |
| **Pattern-matching (6 tests)** | **`dash_duo` (`dash[testing]`)** | 86.37 | 14,395.5 | 1,357.7 | **31.0x slower** (`14.8x` RAM) |
| **Pattern-matching stress (60 tests)** | **`dash-flow`** | **7.20** | **119.9** | **92.8** | 1.0x (*~2.1 min PW / ~14.4 min `dash_duo` est.*) |

Even with full `MATCH`/`ALL`/`ALLSMALLER` binding resolution, dynamic dict-ID tree overlays, and multi-wave `ALLSMALLER` cascades on every test, `dash-flow` finishes 6 tests in **2.79 s** (**4.6x faster** than Playwright, **31.0x faster** than `dash_duo`) and scales to **60 full pattern-matching workflows in 7.20 s** (**119.9 ms/test**, **92.8 MB RSS**).

---

### 4. Dense Plotly Chart Workload (500 Points × 3 Traces, 6 Updates)

![Dense Chart Workload and Per-Page Payload](assets/benchmark_heavy_payload.png)

Switching `/analytics` to `density="dense"` generates 500 `(x, y)` points across 3 scatter traces (1,500 data points per figure) and updates both the chart and summary 6 times (`benchmarks/suites/test_dense_*.py`):

| Tool | Median Runtime (s) | Time / Update Test (ms) | Median Peak RSS (MB) | Slowdown vs. `dash-flow` |
|---|---|---|---|---|
| **`dash-flow`** | **2.45** | **407.7** | **92.0** | 1.0x |
| **Playwright** | 22.26 | 3,710.1 | 1,346.0 | **9.1x slower** |
| **`dash_duo` (`dash[testing]`)** | 64.86 | 10,810.2 | 1,428.5 | **26.5x slower** |

In the browser, Plotly.js must parse, lay out, and paint 1,500 SVG points on every update; in `dash-flow`, the server-side callback produces the real JSON figure payload and verifies trace counts, point lengths, and titles in **2.45 s** total.

---

### 5. AI Agent Payload Size, Token Cost, and Inspection Latency

When an AI coding agent inspects a Dash page to understand its components and callbacks, payload size and latency directly dictate context window burn and iteration speed.

#### 5-Page Aggregate (`/`, `/analytics`, `/workflow`, `/inventory`, `/filters`)

| Inspection Method | Total Bytes | Total Est. Tokens (`~4 chars/tok`) | Total Latency (ms) | Notes |
|---|---|---|---|---|
| **`dflow snapshot --format flat --compact`** | **7,370 B** (`7.20 KB`) | **1,843** | **7.68** | Flat component table with `role`, `options`, `callbacks` |
| **`dflow snapshot --format tree --compact`** | **9,879 B** (`9.65 KB`) | **2,469** | **7.55** | Full UI hierarchy + `triggers` / `updated_by` wiring (incl. dict IDs) |
| **Raw Dash JSON (`/_dash-layout` + `_pages_content`)** | 16,430 B (`16.04 KB`) | 4,108 | 7.44 | Includes style/class noise; no callback wiring or `n_clicks` defaults |
| **Playwright ARIA snapshot (`aria_snapshot()`)** | 3,401 B (`3.32 KB`) | 850 | 3,508.14 | Compact text, **but drops Dash string/dict IDs, `dcc.Store`, options, and callback wiring** (`465x` slower) |
| **Playwright full DOM HTML (`page.content()`)** | 505,385 B (`493.54 KB`) | 126,346 | 1,205.92 | Floods context with React wrappers, `<style>`, and Plotly SVG markup |

#### Per-Page Breakdown

| Page | `dflow` Tree (B / tok / ms) | `dflow` Flat (B / tok / ms) | Raw Dash JSON (B / tok / ms) | Playwright ARIA (B / tok / ms) | Playwright DOM HTML (B / tok / ms) |
|---|---|---|---|---|---|
| **`/`** | 971 B / 243 / 1.52 ms | 810 B / 202 / 1.24 ms | 3,012 B / 753 / 2.11 ms | 496 B / 124 / 267.00 ms | 82,236 B / 20,559 / 172.42 ms |
| **`/analytics`** | 1,242 B / 310 / 1.21 ms | 1,046 B / 262 / 1.36 ms | 2,943 B / 736 / 1.23 ms | 1,179 B / 295 / 2,611.21 ms | 191,195 B / 47,799 / 485.41 ms |
| **`/workflow`** | 720 B / 180 / 1.11 ms | 592 B / 148 / 1.11 ms | 2,363 B / 591 / 1.23 ms | 382 B / 96 / 191.25 ms | 63,908 B / 15,977 / 147.28 ms |
| **`/inventory`** | 2,120 B / 530 / 1.44 ms | 1,548 B / 387 / 1.46 ms | 3,580 B / 895 / 1.34 ms | 695 B / 173 / 212.20 ms | 81,923 B / 20,480 / 185.22 ms |
| **`/filters`** | 4,826 B / 1,206 / 2.27 ms | 3,374 B / 844 / 2.51 ms | 4,532 B / 1,133 / 1.53 ms | 649 B / 162 / 226.48 ms | 86,123 B / 21,531 / 215.59 ms |

Compared to `Playwright DOM HTML`, `dflow snapshot` cuts AI context usage by **98.0% (`51.2x` fewer tokens)** for `tree` (**98.5% / `68.6x` fewer tokens** for `flat`) and responds **160x faster** (`7.55 ms` vs. `1,205.92 ms`). Even on the pattern-matching `/filters` page—where every concrete dict-ID component carries resolved `MATCH`/`ALL`/`ALLSMALLER` `triggers` and `updated_by` edges—`dflow snapshot (flat)` is **25.6% smaller** than Dash's raw layout JSON (`3,374 B` vs. `4,532 B`) and **96.1% smaller (`25.5x` fewer tokens)** than Playwright DOM HTML (`21,531` tokens), while `dflow snapshot (tree)` is **94.4% smaller (`17.8x` fewer tokens)** in `2.27 ms`.

---

## Scope & Trade-Offs: What `dash-flow` Does Not Replace

`dash-flow` tests Dash's real Flask endpoints (`/_dash-layout`, `/_dash-dependencies`, `/_dash-update-component`) and server-side state propagation without a JavaScript engine. That means:

- **Not tested by `dash-flow` today**:
  - **Clientside JavaScript callbacks** (`clientside_callback` / `clientside_function`, including clientside pattern-matching callbacks) — flagged in `dash-flow callbacks`, `dash-flow health` (`warn`), and `Flow.last_not_run`.
  - **`dash.Patch()` partial updates** — emit frontend patch instructions rather than full prop values in-process.
  - **Visual & browser-only behavior** — computed CSS, responsive breakpoints, Plotly.js WebGL/canvas rendering, and third-party browser JS quirks.

**Recommended testing pyramid**: Use `dash-flow` for fast, deterministic coverage of all server-side callbacks (including `MATCH`, `ALL`, and `ALLSMALLER` pattern matching), multi-page flows, `dcc.Store` cascades, dynamic `children`, and `PreventUpdate`/`no_update` branches, and keep a small targeted Playwright suite solely for clientside JS callbacks and visual layout checks.

---

## Reproducing These Benchmarks

Install the optional `bench` dependency group (Playwright, `dash[testing]`, `psutil`, `matplotlib`) and run the harness + chart generator:

```sh
uv sync --group bench
uv run python -m benchmarks.run_benchmarks
uv run python -m benchmarks.plot_results
```

If Playwright needs its own Chromium download on your machine (when `/usr/bin/chromium` is absent), run `uv run playwright install chromium` first. Plain `uv run pytest` only runs [`tests/`](../tests/) (`testpaths = ["tests"]` in [`pyproject.toml`](../pyproject.toml)), keeping your normal test loop free of browser overhead.
