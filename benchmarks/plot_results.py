"""Generate publication-quality benchmark charts from benchmarks/results.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
RESULTS_PATH = ROOT / "benchmarks" / "results.json"
ASSETS_DIR = ROOT / "docs" / "assets"

TOOL_LABELS = {
    "dash_flow": "dash-flow",
    "playwright": "Playwright",
    "dash_duo": "dash[testing]\n(Selenium)",
}
TOOL_LABELS_INLINE = {
    "dash_flow": "dash-flow (in-process)",
    "playwright": "Playwright (headless Chromium)",
    "dash_duo": "dash[testing] (Selenium)",
}
TOOL_COLORS = {
    "dash_flow": "#0F766E",
    "playwright": "#2563EB",
    "dash_duo": "#D97706",
}

METHOD_LABELS = {
    "dflow_snapshot_tree": "dflow snapshot\n(tree)",
    "dflow_snapshot_flat": "dflow snapshot\n(flat)",
    "playwright_aria": "Playwright\nARIA",
    "raw_dash_json": "Raw Dash\nJSON",
    "playwright_dom_html": "Playwright\nDOM HTML",
}
METHOD_COLORS = {
    "dflow_snapshot_tree": "#0F766E",
    "dflow_snapshot_flat": "#14B8A6",
    "playwright_aria": "#2563EB",
    "raw_dash_json": "#64748B",
    "playwright_dom_html": "#94A3B8",
}


def _configure_style() -> None:
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
            "axes.edgecolor": "#CBD5E1",
            "axes.linewidth": 0.9,
            "axes.titlesize": 11.5,
            "axes.titleweight": "bold",
            "axes.labelsize": 10,
            "xtick.labelsize": 9,
            "ytick.labelsize": 9,
            "figure.facecolor": "#FFFFFF",
            "axes.facecolor": "#FFFFFF",
        }
    )


def _index_suites(suites: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(entry["scenario"], entry["tool"]): entry for entry in suites}


def _payload_totals(payloads: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    totals: dict[str, dict[str, float]] = {}
    for entry in payloads:
        method = entry["method"]
        bucket = totals.setdefault(method, {"bytes": 0.0, "tokens": 0.0, "latency_ms": 0.0})
        bucket["bytes"] += entry["bytes"]
        bucket["tokens"] += entry["est_tokens"]
        bucket["latency_ms"] += entry["latency_ms"]
    return totals


def _style_axis(ax: plt.Axes) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="y", linestyle="--", alpha=0.35, color="#94A3B8")
    ax.set_axisbelow(True)


def plot_headline(
    suite_map: dict[tuple[str, str], dict[str, Any]],
    payloads: list[dict[str, Any]],
) -> None:
    fig, axes = plt.subplots(1, 3, figsize=(15.5, 4.9), constrained_layout=True)
    tools = ("dash_flow", "playwright", "dash_duo")
    x = np.arange(len(tools))

    # Panel A: Core 6-test suite runtime
    ax = axes[0]
    _style_axis(ax)
    runtimes = [suite_map[("core_6", t)]["median_s"] for t in tools]
    base_rt = runtimes[0]
    bars = ax.bar(x, runtimes, width=0.55, color=[TOOL_COLORS[t] for t in tools])
    ax.set_title("Core 6-Test Suite Runtime\n(Lower is faster)", pad=10)
    ax.set_ylabel("Wall-clock seconds")
    ax.set_xticks(x, [TOOL_LABELS[t] for t in tools])
    ax.set_ylim(0, max(runtimes) * 1.24)
    for bar, val in zip(bars, runtimes, strict=True):
        ratio = val / base_rt if base_rt > 0 else 1.0
        label = f"{val:.2f}s\n(baseline)" if ratio < 1.05 else f"{val:.2f}s\n({ratio:.0f}x slower)"
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            val + max(runtimes) * 0.025,
            label,
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
            color="#1E293B",
        )

    # Panel B: Peak process-tree RSS memory
    ax = axes[1]
    _style_axis(ax)
    rss = [suite_map[("core_6", t)]["median_peak_rss_mb"] for t in tools]
    bars = ax.bar(x, rss, width=0.55, color=[TOOL_COLORS[t] for t in tools])
    ax.set_title("Peak Process-Tree Memory\n(Lower is lighter)", pad=10)
    ax.set_ylabel("Peak RSS (MB)")
    ax.set_xticks(x, [TOOL_LABELS[t] for t in tools])
    ax.set_ylim(0, max(rss) * 1.22)
    for bar, val in zip(bars, rss, strict=True):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            val + max(rss) * 0.025,
            f"{val:.0f} MB",
            ha="center",
            va="bottom",
            fontsize=9,
            fontweight="bold",
            color="#1E293B",
        )

    # Panel C: AI agent payload tokens (5-page total, log scale)
    ax = axes[2]
    _style_axis(ax)
    totals = _payload_totals(payloads)
    methods = (
        "dflow_snapshot_tree",
        "dflow_snapshot_flat",
        "playwright_aria",
        "raw_dash_json",
        "playwright_dom_html",
    )
    xm = np.arange(len(methods))
    tokens = [totals[m]["tokens"] for m in methods]
    bars = ax.bar(xm, tokens, width=0.58, color=[METHOD_COLORS[m] for m in methods])
    ax.set_yscale("log")
    ax.set_title(
        "AI Agent Payload Size (5 Pages)\n(Est. tokens, ~4 chars/token, log scale)", pad=10
    )
    ax.set_ylabel("Estimated tokens (log scale)")
    ax.set_xticks(xm, [METHOD_LABELS[m] for m in methods], fontsize=8)
    ax.set_ylim(200, max(tokens) * 3.2)
    for bar, val in zip(bars, tokens, strict=True):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            val * 1.18,
            f"{int(val):,}",
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
            color="#1E293B",
        )

    fig.suptitle(
        "OpsPulse 5-Page Dash App Benchmark: dash-flow vs Playwright vs dash[testing] (Selenium)",
        fontsize=13,
        fontweight="bold",
        color="#0F172A",
    )
    out_path = ASSETS_DIR / "benchmark_headline.png"
    fig.savefig(out_path, dpi=200)
    plt.close(fig)


def plot_scaling(suite_map: dict[tuple[str, str], dict[str, Any]]) -> None:
    fig, ax = plt.subplots(figsize=(9.5, 5.2), constrained_layout=True)
    _style_axis(ax)

    scenarios = ("cold_start_1", "core_6", "scale_24", "scale_60")
    counts = [1, 6, 24, 60]

    for tool in ("dash_duo", "playwright", "dash_flow"):
        ys = [suite_map[(sc, tool)]["median_s"] for sc in scenarios]
        ax.plot(
            counts,
            ys,
            marker="o",
            linewidth=2.5,
            markersize=7,
            color=TOOL_COLORS[tool],
            label=TOOL_LABELS_INLINE[tool],
        )
        for x_val, y_val in zip(counts, ys, strict=True):
            if tool == "dash_flow":
                offset = (0, -13)
                ha, va = "center", "top"
            elif tool == "playwright" and x_val == 1:
                offset = (-6, 5)
                ha, va = "right", "bottom"
            elif tool == "dash_duo" and x_val == 1:
                offset = (0, 14)
                ha, va = "center", "bottom"
            else:
                offset = (0, 8)
                ha, va = "center", "bottom"
            ax.annotate(
                f"{y_val:.1f}s" if y_val >= 10 else f"{y_val:.2f}s",
                (x_val, y_val),
                textcoords="offset points",
                xytext=offset,
                ha=ha,
                va=va,
                fontsize=8.5,
                fontweight="bold",
                color=TOOL_COLORS[tool],
            )

    stress = suite_map.get(("stress_240", "dash_flow"))
    if stress is not None:
        note = (
            f"Heavy-load stress run (240 tests):\n"
            f"dash-flow completed all 240 workflow tests in {stress['median_s']:.2f}s "
            f"({stress['ms_per_test']:.1f} ms/test, {stress['median_peak_rss_mb']:.0f} MB RSS)"
        )
        ax.text(
            0.03,
            0.73,
            note,
            transform=ax.transAxes,
            fontsize=8.8,
            color="#0F172A",
            bbox={
                "boxstyle": "round,pad=0.5",
                "facecolor": "#F0FDFA",
                "edgecolor": "#0F766E",
                "linewidth": 1.0,
            },
        )

    max_y = max(suite_map[(sc, t)]["median_s"] for sc in scenarios for t in TOOL_COLORS)
    ax.set_xlim(-3.5, 63.0)
    ax.set_ylim(-max_y * 0.08, max_y * 1.15)
    ax.set_xticks(counts, [f"{c} test{'s' if c > 1 else ''}" for c in counts])
    ax.set_xlabel("Suite size (OpsPulse workflow tests)")
    ax.set_ylabel("Wall-clock seconds (lower is faster)")
    ax.set_title("Suite Scaling: Wall-Clock Time Across 1 to 60 Tests", pad=10)
    ax.legend(loc="upper left", frameon=True, facecolor="#FFFFFF", edgecolor="#CBD5E1")

    out_path = ASSETS_DIR / "benchmark_scaling.png"
    fig.savefig(out_path, dpi=200)
    plt.close(fig)


def plot_heavy_and_payload(
    suite_map: dict[tuple[str, str], dict[str, Any]],
    payloads: list[dict[str, Any]],
) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.0), constrained_layout=True)

    # Left panel: Dense Plotly chart workload (500 pts x 3 traces, 6 updates)
    ax = axes[0]
    _style_axis(ax)
    tools = ("dash_flow", "playwright", "dash_duo")
    x = np.arange(len(tools))
    runtimes = [suite_map[("dense_chart_6", t)]["median_s"] for t in tools]
    rss_vals = [suite_map[("dense_chart_6", t)]["median_peak_rss_mb"] for t in tools]
    bars = ax.bar(x, runtimes, width=0.52, color=[TOOL_COLORS[t] for t in tools])
    ax.set_title("Dense Chart Workload (6 updates, 500 pts x 3 traces)\n(Lower is faster)", pad=10)
    ax.set_ylabel("Wall-clock seconds")
    ax.set_xticks(x, [TOOL_LABELS[t] for t in tools])
    ax.set_ylim(0, max(runtimes) * 1.24)
    for bar, rt, mem in zip(bars, runtimes, rss_vals, strict=True):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            rt + max(runtimes) * 0.025,
            f"{rt:.2f}s\n({mem:.0f} MB RSS)",
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
            color="#1E293B",
        )

    # Right panel: Per-page payload size in KB
    ax = axes[1]
    _style_axis(ax)
    pages = ("/", "/analytics", "/workflow", "/inventory", "/filters")
    methods = (
        "dflow_snapshot_tree",
        "dflow_snapshot_flat",
        "playwright_aria",
        "raw_dash_json",
        "playwright_dom_html",
    )
    lookup = {(p["page"], p["method"]): p["bytes"] / 1024.0 for p in payloads}
    xp = np.arange(len(pages))
    width = 0.15
    offsets = np.linspace(-2 * width, 2 * width, len(methods))

    for offset, method in zip(offsets, methods, strict=True):
        vals = [lookup[(page, method)] for page in pages]
        ax.bar(
            xp + offset,
            vals,
            width=width,
            color=METHOD_COLORS[method],
            label=METHOD_LABELS[method].replace("\n", " "),
        )

    ax.set_yscale("log")
    ax.set_ylim(0.15, 650)
    ax.set_title(
        "Per-Page Inspection Payload Size\n(KB, log scale — lower means less AI context noise)",
        pad=10,
    )
    ax.set_ylabel("Payload size (KB, log scale)")
    ax.set_xticks(xp, pages)
    ax.legend(loc="upper left", fontsize=8, frameon=True, facecolor="#FFFFFF", edgecolor="#CBD5E1")

    out_path = ASSETS_DIR / "benchmark_heavy_payload.png"
    fig.savefig(out_path, dpi=200)
    plt.close(fig)


def plot_pattern_matching(
    suite_map: dict[tuple[str, str], dict[str, Any]],
    payloads: list[dict[str, Any]],
) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.0), constrained_layout=True)

    # Left panel: Pattern-matching suite runtime (6 tests)
    ax = axes[0]
    _style_axis(ax)
    tools = ("dash_flow", "playwright", "dash_duo")
    x = np.arange(len(tools))
    runtimes = [suite_map[("pattern_match_6", t)]["median_s"] for t in tools]
    rss_vals = [suite_map[("pattern_match_6", t)]["median_peak_rss_mb"] for t in tools]
    base_rt = runtimes[0]
    bars = ax.bar(x, runtimes, width=0.52, color=[TOOL_COLORS[t] for t in tools])
    ax.set_title(
        "Pattern-Matching Suite (6 tests: MATCH / ALL / ALLSMALLER)\n(Lower is faster)", pad=10
    )
    ax.set_ylabel("Wall-clock seconds")
    ax.set_xticks(x, [TOOL_LABELS[t] for t in tools])
    ax.set_ylim(0, max(runtimes) * 1.28)
    for bar, rt, mem in zip(bars, runtimes, rss_vals, strict=True):
        ratio = rt / base_rt if base_rt > 0 else 1.0
        speed_note = "baseline" if ratio < 1.05 else f"{ratio:.1f}x slower"
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            rt + max(runtimes) * 0.025,
            f"{rt:.2f}s ({speed_note})\n{mem:.0f} MB RSS",
            ha="center",
            va="bottom",
            fontsize=8.3,
            fontweight="bold",
            color="#1E293B",
        )

    pm_stress = suite_map.get(("pattern_stress_60", "dash_flow"))
    if pm_stress is not None:
        note = (
            f"60-test pattern-matching stress:\n"
            f"dash-flow: {pm_stress['median_s']:.2f}s "
            f"({pm_stress['ms_per_test']:.1f} ms/test, "
            f"{pm_stress['median_peak_rss_mb']:.0f} MB RSS)"
        )
        ax.text(
            0.03,
            0.84,
            note,
            transform=ax.transAxes,
            fontsize=8.3,
            color="#0F172A",
            bbox={
                "boxstyle": "round,pad=0.45",
                "facecolor": "#F0FDFA",
                "edgecolor": "#0F766E",
                "linewidth": 1.0,
            },
        )

    # Right panel: /filters page AI agent payload tokens (log scale)
    ax = axes[1]
    _style_axis(ax)
    filters_lookup = {p["method"]: p for p in payloads if p["page"] == "/filters"}
    methods = (
        "dflow_snapshot_tree",
        "dflow_snapshot_flat",
        "playwright_aria",
        "raw_dash_json",
        "playwright_dom_html",
    )
    xm = np.arange(len(methods))
    tokens = [filters_lookup[m]["est_tokens"] for m in methods]
    latencies = [filters_lookup[m]["latency_ms"] for m in methods]
    bars = ax.bar(xm, tokens, width=0.58, color=[METHOD_COLORS[m] for m in methods])
    ax.set_yscale("log")
    ax.set_title(
        "/filters Pattern-Matching Page Payload\n(Est. tokens, ~4 chars/token, log scale)", pad=10
    )
    ax.set_ylabel("Estimated tokens (log scale)")
    ax.set_xticks(xm, [METHOD_LABELS[m] for m in methods], fontsize=8)
    ax.set_ylim(50, max(tokens) * 3.8)
    for bar, tok, lat in zip(bars, tokens, latencies, strict=True):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            tok * 1.18,
            f"{int(tok):,}\n({lat:.0f} ms)",
            ha="center",
            va="bottom",
            fontsize=8.0,
            fontweight="bold",
            color="#1E293B",
        )

    out_path = ASSETS_DIR / "benchmark_pattern_matching.png"
    fig.savefig(out_path, dpi=200)
    plt.close(fig)


def main() -> None:
    _configure_style()
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    raw = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
    suite_map = _index_suites(raw["suites"])
    payloads = raw["payloads"]

    plot_headline(suite_map, payloads)
    plot_scaling(suite_map)
    plot_heavy_and_payload(suite_map, payloads)
    plot_pattern_matching(suite_map, payloads)
    print(f"Generated charts in {ASSETS_DIR}")


if __name__ == "__main__":
    main()
