"""Benchmark runner comparing dash-flow, Playwright, and dash[testing] (dash_duo)."""

from __future__ import annotations

import json
import logging
import os
import platform
import socket
import statistics
import subprocess
import threading
import time
import urllib.request
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import Any

import psutil
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from dash_flow.layout import fill_defaults, snapshot
from dash_flow.load import from_app

ROOT = Path(__file__).resolve().parent.parent
VENV_PYTHON = ROOT / ".venv" / "bin" / "python"
VENV_PYTEST = ROOT / ".venv" / "bin" / "pytest"
RESULTS_PATH = ROOT / "benchmarks" / "results.json"
CHROMIUM_PATH = Path("/usr/bin/chromium")
PAGES = ("/", "/analytics", "/workflow", "/inventory", "/filters")


@dataclass(frozen=True, slots=True)
class RunSample:
    duration_s: float
    peak_rss_mb: float


@dataclass(frozen=True, slots=True)
class SuiteSummary:
    tool: str
    scenario: str
    test_count: int
    scale: int
    runs: tuple[RunSample, ...]
    median_s: float
    min_s: float
    max_s: float
    ms_per_test: float
    median_peak_rss_mb: float
    max_peak_rss_mb: float


@dataclass(frozen=True, slots=True)
class PayloadMetric:
    page: str
    method: str
    bytes: int
    chars: int
    est_tokens: int
    latency_ms: float


def _read_cmd_version(cmd: list[str]) -> str:
    try:
        out = subprocess.check_output(cmd, text=True, stderr=subprocess.STDOUT, timeout=5)
        return out.strip().splitlines()[0]
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _cpu_model() -> str:
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    return platform.processor() or "unknown"


def collect_environment() -> dict[str, Any]:
    return {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "cpu_model": _cpu_model(),
        "cpu_cores_logical": os.cpu_count() or 0,
        "ram_gb": round(psutil.virtual_memory().total / (1024**3), 1),
        "python": platform.python_version(),
        "dash": pkg_version("dash"),
        "dash_flow": pkg_version("python-dash-flow"),
        "playwright": pkg_version("playwright"),
        "selenium": pkg_version("selenium"),
        "chromium": _read_cmd_version(["chromium", "--version"]),
        "chromedriver": _read_cmd_version(["chromedriver", "--version"]),
    }


def _tree_rss_bytes(proc: psutil.Process) -> int:
    total = 0
    try:
        total += proc.memory_info().rss
        children = proc.children(recursive=True)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return total
    for child in children:
        try:
            total += child.memory_info().rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return total


def run_pytest_measured(
    suite_path: str,
    *,
    scale: int,
    k_expr: str | None = None,
) -> RunSample:
    cmd = [str(VENV_PYTEST), suite_path, "-q", "--tb=short"]
    if k_expr is not None:
        cmd.extend(["-k", k_expr])
    env = {**os.environ, "BENCH_SCALE": str(scale)}

    start = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    ps_proc = psutil.Process(proc.pid)
    peak_rss = _tree_rss_bytes(ps_proc)

    while proc.poll() is None:
        rss = _tree_rss_bytes(ps_proc)
        if rss > peak_rss:
            peak_rss = rss
        time.sleep(0.025)

    elapsed = time.perf_counter() - start
    output = proc.stdout.read() if proc.stdout else ""
    if proc.returncode != 0:
        raise RuntimeError(
            f"Benchmark command failed ({proc.returncode}): {' '.join(cmd)}\n{output}"
        )

    return RunSample(
        duration_s=round(elapsed, 4),
        peak_rss_mb=round(peak_rss / (1024**2), 2),
    )


def summarize_runs(
    *,
    tool: str,
    scenario: str,
    test_count: int,
    scale: int,
    runs: list[RunSample],
) -> SuiteSummary:
    durations = [r.duration_s for r in runs]
    rss_values = [r.peak_rss_mb for r in runs]
    median_s = round(statistics.median(durations), 4)
    return SuiteSummary(
        tool=tool,
        scenario=scenario,
        test_count=test_count,
        scale=scale,
        runs=tuple(runs),
        median_s=median_s,
        min_s=min(durations),
        max_s=max(durations),
        ms_per_test=round((median_s * 1000.0) / test_count, 2),
        median_peak_rss_mb=round(statistics.median(rss_values), 2),
        max_peak_rss_mb=max(rss_values),
    )


@dataclass(frozen=True, slots=True)
class SuiteSpec:
    tool: str
    scenario: str
    suite_path: str
    test_count: int
    scale: int
    repeats: int
    k_expr: str | None = None


def run_suite_benchmark(spec: SuiteSpec) -> SuiteSummary:
    print(
        f"[bench] {spec.scenario:14s} | {spec.tool:10s} | "
        f"tests={spec.test_count:3d} | runs={spec.repeats}",
        flush=True,
    )
    runs: list[RunSample] = []
    for run_idx in range(1, spec.repeats + 1):
        sample = run_pytest_measured(spec.suite_path, scale=spec.scale, k_expr=spec.k_expr)
        runs.append(sample)
        print(
            f"  run {run_idx}/{spec.repeats}: {sample.duration_s:.3f}s | "
            f"peak RSS {sample.peak_rss_mb:.1f} MB",
            flush=True,
        )
    return summarize_runs(
        tool=spec.tool,
        scenario=spec.scenario,
        test_count=spec.test_count,
        scale=spec.scale,
        runs=runs,
    )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_ready(url: str) -> None:
    for _ in range(100):
        try:
            with urllib.request.urlopen(f"{url}/_dash-layout", timeout=0.5) as resp:
                if resp.status == 200:
                    return
        except OSError:
            pass
    raise TimeoutError(f"Server did not become ready at {url}")


def _payload_entry(page: str, method: str, text: str, latency_ms: float) -> PayloadMetric:
    chars = len(text)
    return PayloadMetric(
        page=page,
        method=method,
        bytes=len(text.encode("utf-8")),
        chars=chars,
        est_tokens=round(chars / 4),
        latency_ms=round(latency_ms, 2),
    )


def _compact_json(data: Any) -> str:
    return json.dumps(data, separators=(",", ":"))


def measure_payloads() -> list[PayloadMetric]:
    from benchmarks.app.app import app

    print("[bench] Measuring AI agent payload sizes & inspection latency...", flush=True)
    app_sess = from_app(app)
    metrics: list[PayloadMetric] = []

    # Warm up Dash endpoints once
    app_sess.dependencies()
    app_sess.page_layout("/")

    for path in PAGES:
        t0 = time.perf_counter()
        deps = app_sess.dependencies()
        tree = fill_defaults(app_sess.page_layout(path), deps)
        tree_view = snapshot(tree, deps, "tree")
        tree_json = _compact_json(tree_view.to_json())  # type: ignore[union-attr]
        tree_ms = (time.perf_counter() - t0) * 1000.0
        metrics.append(_payload_entry(path, "dflow_snapshot_tree", tree_json, tree_ms))

        t1 = time.perf_counter()
        deps = app_sess.dependencies()
        tree = fill_defaults(app_sess.page_layout(path), deps)
        flat_view = snapshot(tree, deps, "flat")
        flat_json = _compact_json([row.to_json() for row in flat_view])  # type: ignore[union-attr]
        flat_ms = (time.perf_counter() - t1) * 1000.0
        metrics.append(_payload_entry(path, "dflow_snapshot_flat", flat_json, flat_ms))

        t2 = time.perf_counter()
        raw_shell = app_sess.client.get(f"/_dash-layout?path={path}").get_json()
        raw_page = app_sess.page_layout(path).model_dump()
        raw_json = _compact_json({"shell": raw_shell, "page": raw_page})
        raw_ms = (time.perf_counter() - t2) * 1000.0
        metrics.append(_payload_entry(path, "raw_dash_json", raw_json, raw_ms))

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    port = _free_port()
    server = make_server("127.0.0.1", port, app.server, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    _wait_ready(url)

    try:
        with sync_playwright() as pw:
            kwargs: dict[str, Any] = {"headless": True}
            if CHROMIUM_PATH.exists():
                kwargs["executable_path"] = str(CHROMIUM_PATH)
            browser = pw.chromium.launch(**kwargs)
            context = browser.new_context()
            page = context.new_page()
            # Warm up browser/Dash bundle once
            page.goto(url)
            page.locator("h1").wait_for()

            for path in PAGES:
                t3 = time.perf_counter()
                page.goto(f"{url}{path}")
                page.locator("h1").wait_for()
                if path == "/analytics":
                    page.locator("#analytics-chart .main-svg").first.wait_for()
                elif path == "/filters":
                    page.locator("#pm-summary").wait_for()
                aria_text = page.locator("body").aria_snapshot()
                aria_ms = (time.perf_counter() - t3) * 1000.0
                metrics.append(_payload_entry(path, "playwright_aria", aria_text, aria_ms))

                t4 = time.perf_counter()
                page.goto(f"{url}{path}")
                page.locator("h1").wait_for()
                if path == "/analytics":
                    page.locator("#analytics-chart .main-svg").first.wait_for()
                elif path == "/filters":
                    page.locator("#pm-summary").wait_for()
                dom_html = page.content()
                dom_ms = (time.perf_counter() - t4) * 1000.0
                metrics.append(_payload_entry(path, "playwright_dom_html", dom_html, dom_ms))

            context.close()
            browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=2)

    return metrics


def main() -> None:
    env_info = collect_environment()
    summaries: list[SuiteSummary] = []

    suites = {
        "dash_flow": "benchmarks/suites/test_dash_flow.py",
        "playwright": "benchmarks/suites/test_playwright.py",
        "dash_duo": "benchmarks/suites/test_dash_duo.py",
    }

    # 1. Cold start (1 test)
    for tool, path in suites.items():
        summaries.append(
            run_suite_benchmark(
                SuiteSpec(
                    tool=tool,
                    scenario="cold_start_1",
                    suite_path=path,
                    test_count=1,
                    scale=1,
                    repeats=3,
                    k_expr="test_overview_initial_and_region_switch",
                )
            )
        )

    # 2. Core workflow suite (6 tests)
    for tool, path in suites.items():
        summaries.append(
            run_suite_benchmark(
                SuiteSpec(
                    tool=tool,
                    scenario="core_6",
                    suite_path=path,
                    test_count=6,
                    scale=1,
                    repeats=3,
                )
            )
        )

    # 3. Scaling suite (24 and 60 tests)
    for tool, path in suites.items():
        summaries.append(
            run_suite_benchmark(
                SuiteSpec(
                    tool=tool,
                    scenario="scale_24",
                    suite_path=path,
                    test_count=24,
                    scale=4,
                    repeats=2,
                )
            )
        )

    pw_60_summary = None
    for tool, path in suites.items():
        repeats = 2 if tool == "dash_flow" else 1
        summary = run_suite_benchmark(
            SuiteSpec(
                tool=tool,
                scenario="scale_60",
                suite_path=path,
                test_count=60,
                scale=10,
                repeats=repeats,
            )
        )
        summaries.append(summary)
        if tool == "playwright":
            pw_60_summary = summary

    # 4. Heavy-load stress test (240 tests)
    summaries.append(
        run_suite_benchmark(
            SuiteSpec(
                tool="dash_flow",
                scenario="stress_240",
                suite_path=suites["dash_flow"],
                test_count=240,
                scale=40,
                repeats=2,
            )
        )
    )
    if pw_60_summary is not None and pw_60_summary.median_s <= 30.0:
        summaries.append(
            run_suite_benchmark(
                SuiteSpec(
                    tool="playwright",
                    scenario="stress_240",
                    suite_path=suites["playwright"],
                    test_count=240,
                    scale=40,
                    repeats=1,
                )
            )
        )

    # 5. Dense Plotly chart workload (500 pts x 3 traces, 6 updates)
    dense_suites = (
        ("dash_flow", "benchmarks/suites/test_dense_dash_flow.py", 2),
        ("playwright", "benchmarks/suites/test_dense_playwright.py", 2),
        ("dash_duo", "benchmarks/suites/test_dense_dash_duo.py", 1),
    )
    for tool, path, repeats in dense_suites:
        summaries.append(
            run_suite_benchmark(
                SuiteSpec(
                    tool=tool,
                    scenario="dense_chart_6",
                    suite_path=path,
                    test_count=6,
                    scale=1,
                    repeats=repeats,
                )
            )
        )

    # 6. Pattern-matching workload (MATCH, ALL, ALLSMALLER, dynamic mount/unmount)
    pattern_suites = (
        ("dash_flow", "benchmarks/suites/test_pattern_dash_flow.py", 3),
        ("playwright", "benchmarks/suites/test_pattern_playwright.py", 2),
        ("dash_duo", "benchmarks/suites/test_pattern_dash_duo.py", 1),
    )
    for tool, path, repeats in pattern_suites:
        summaries.append(
            run_suite_benchmark(
                SuiteSpec(
                    tool=tool,
                    scenario="pattern_match_6",
                    suite_path=path,
                    test_count=6,
                    scale=1,
                    repeats=repeats,
                )
            )
        )
    summaries.append(
        run_suite_benchmark(
            SuiteSpec(
                tool="dash_flow",
                scenario="pattern_stress_60",
                suite_path="benchmarks/suites/test_pattern_dash_flow.py",
                test_count=60,
                scale=10,
                repeats=2,
            )
        )
    )

    payload_metrics = measure_payloads()

    results = {
        "environment": env_info,
        "suites": [asdict(s) for s in summaries],
        "payloads": [asdict(p) for p in payload_metrics],
    }
    RESULTS_PATH.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"[bench] Wrote {RESULTS_PATH}", flush=True)


if __name__ == "__main__":
    main()
