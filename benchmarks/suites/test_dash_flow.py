"""dash-flow workflow benchmark suite (6 scenarios * BENCH_SCALE)."""

from __future__ import annotations

import pytest

from benchmarks.app.app import app
from benchmarks.suites.helpers import (
    INVENTORY_CASES,
    METRICS,
    QUERIES,
    REGIONS,
    SEGMENTS,
    bench_scale,
    expected_analytics_summary,
    expected_analytics_title,
    expected_inventory_count,
    expected_inventory_summary,
    expected_overview,
)
from dash_flow.testing import (
    DashFlowFactory,
    click,
    expect,
    expect_absent,
    expect_changed,
    expect_present,
    expect_unchanged,
    goto,
    matches,
    set_prop,
)

SCALE_INDICES = list(range(bench_scale()))


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_overview_initial_and_region_switch(dash_flow: DashFlowFactory, idx: int) -> None:
    region = REGIONS[idx % len(REGIONS)]
    rev, orders, status = expected_overview(region)
    (
        dash_flow(app)
        | expect("kpi-revenue.children", "$4.82M")
        | expect("kpi-orders.children", "18,420")
        | set_prop("overview-region.value", region)
        | expect_changed("kpi-revenue.children", rev)
        | expect_changed("kpi-orders.children", orders)
        | expect_changed("kpi-status.children", status)
        | expect("app-session-store.data.region", region)
    )


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_analytics_cascade_and_chart_render(dash_flow: DashFlowFactory, idx: int) -> None:
    metric = METRICS[idx % len(METRICS)]
    segment = SEGMENTS[idx % len(SEGMENTS)]
    (
        dash_flow(app)
        | goto("/analytics")
        | expect("analytics-summary.children", expected_analytics_summary("revenue", "all", 12))
        | set_prop("analytics-metric.value", metric)
        | set_prop("analytics-segment.value", segment)
        | expect("analytics-summary.children", expected_analytics_summary(metric, segment, 12))
        | expect(
            "analytics-chart.figure.layout.title.text", expected_analytics_title(metric, segment)
        )
        | expect(
            "analytics-chart.figure.data",
            matches(lambda data: isinstance(data, list) and len(data) == 3, "3 traces"),
        )
    )


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_workflow_dynamic_children(dash_flow: DashFlowFactory, idx: int) -> None:
    query = f"{QUERIES[idx % len(QUERIES)]}-{idx}"
    (
        dash_flow(app)
        | goto("/workflow")
        | expect_absent("wf-results-list")
        | set_prop("wf-query.value", query)
        | click("wf-search-btn")
        | expect_changed("wf-status.children", f"found:{query}")
        | expect_present("wf-results-list")
        | expect("wf-item-1.children", f"Item 1: {query}")
        | expect("wf-item-2.children", f"Item 2: {query}")
        | expect("wf-item-3.children", f"Item 3: {query}")
    )


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_workflow_prevent_update_and_partial_no_update(
    dash_flow: DashFlowFactory, idx: int
) -> None:
    seed = f"seed-{idx}"
    seeded = (
        dash_flow(app)
        | goto("/workflow")
        | set_prop("wf-query.value", seed)
        | click("wf-search-btn")
        | expect("wf-status.children", f"found:{seed}")
        | expect("wf-item-1.children", f"Item 1: {seed}")
    )
    (
        seeded
        | set_prop("wf-query.value", "noop")
        | click("wf-search-btn")
        | expect_unchanged("wf-status.children")
        | expect_unchanged("wf-results-container.children")
        | expect("wf-status.children", f"found:{seed}")
        | expect("wf-item-1.children", f"Item 1: {seed}")
        | set_prop("wf-query.value", "partial")
        | click("wf-search-btn")
        | expect_changed("wf-status.children", "partial-ok")
        | expect_unchanged("wf-results-container.children")
        | expect("wf-item-1.children", f"Item 1: {seed}")
    )


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_inventory_filter_and_reset(dash_flow: DashFlowFactory, idx: int) -> None:
    warehouse, threshold = INVENTORY_CASES[idx % len(INVENTORY_CASES)]
    count = expected_inventory_count(warehouse, threshold)
    (
        dash_flow(app)
        | goto("/inventory")
        | expect("inv-table-summary.children", expected_inventory_summary("west", 50))
        | set_prop("inv-warehouse.value", warehouse)
        | set_prop("inv-threshold.value", threshold)
        | click("inv-apply-btn")
        | expect_changed(
            "inv-table-summary.children", expected_inventory_summary(warehouse, threshold)
        )
        | expect(
            "inv-rows.children",
            matches(lambda rows: isinstance(rows, list) and len(rows) == count, f"{count} rows"),
        )
        | click("inv-reset-btn")
        | expect_changed("inv-table-summary.children", expected_inventory_summary("west", 50))
        | expect("inv-warehouse.value", "west")
        | expect("inv-threshold.value", 50)
    )


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_multipage_navigation_and_shell_store(dash_flow: DashFlowFactory, idx: int) -> None:
    region = REGIONS[idx % len(REGIONS)]
    metric = METRICS[idx % len(METRICS)]
    _, _, status = expected_overview(region)
    (
        dash_flow(app)
        | set_prop("overview-region.value", region)
        | expect("kpi-status.children", status)
        | goto("/analytics")
        | set_prop("analytics-metric.value", metric)
        | expect("analytics-summary.children", expected_analytics_summary(metric, "all", 12))
        | goto("/inventory")
        | expect("inv-table-summary.children", expected_inventory_summary("west", 50))
    )
