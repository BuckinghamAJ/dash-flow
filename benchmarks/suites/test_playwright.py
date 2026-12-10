"""Playwright (headless Chromium) workflow benchmark suite (6 scenarios * BENCH_SCALE)."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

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
    pw_select_dropdown,
    pw_select_radio,
)

SCALE_INDICES = list(range(bench_scale()))


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_overview_initial_and_region_switch(pw_page: Page, dash_server_url: str, idx: int) -> None:
    region = REGIONS[idx % len(REGIONS)]
    rev, orders, status = expected_overview(region)
    pw_page.goto(dash_server_url)
    expect(pw_page.locator("#kpi-revenue")).to_have_text("$4.82M")
    expect(pw_page.locator("#kpi-orders")).to_have_text("18,420")
    pw_select_dropdown(pw_page, "overview-region", region)
    expect(pw_page.locator("#kpi-revenue")).to_have_text(rev)
    expect(pw_page.locator("#kpi-orders")).to_have_text(orders)
    expect(pw_page.locator("#kpi-status")).to_have_text(status)


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_analytics_cascade_and_chart_render(pw_page: Page, dash_server_url: str, idx: int) -> None:
    metric = METRICS[idx % len(METRICS)]
    segment = SEGMENTS[idx % len(SEGMENTS)]
    pw_page.goto(f"{dash_server_url}/analytics")
    expect(pw_page.locator("#analytics-summary")).to_have_text(
        expected_analytics_summary("revenue", "all", 12)
    )
    pw_select_dropdown(pw_page, "analytics-metric", metric)
    pw_select_radio(pw_page, "analytics-segment", segment)
    expect(pw_page.locator("#analytics-summary")).to_have_text(
        expected_analytics_summary(metric, segment, 12)
    )
    expect(pw_page.locator("#analytics-chart .gtitle")).to_have_text(
        expected_analytics_title(metric, segment)
    )
    expect(pw_page.locator("#analytics-chart .scatterlayer .trace")).to_have_count(3)


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_workflow_dynamic_children(pw_page: Page, dash_server_url: str, idx: int) -> None:
    query = f"{QUERIES[idx % len(QUERIES)]}-{idx}"
    pw_page.goto(f"{dash_server_url}/workflow")
    expect(pw_page.locator("#wf-results-list")).to_have_count(0)
    pw_page.locator("#wf-query").fill(query)
    pw_page.locator("#wf-search-btn").click()
    expect(pw_page.locator("#wf-status")).to_have_text(f"found:{query}")
    expect(pw_page.locator("#wf-results-list")).to_be_visible()
    expect(pw_page.locator("#wf-item-1")).to_have_text(f"Item 1: {query}")
    expect(pw_page.locator("#wf-item-2")).to_have_text(f"Item 2: {query}")
    expect(pw_page.locator("#wf-item-3")).to_have_text(f"Item 3: {query}")


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_workflow_prevent_update_and_partial_no_update(
    pw_page: Page, dash_server_url: str, idx: int
) -> None:
    seed = f"seed-{idx}"
    pw_page.goto(f"{dash_server_url}/workflow")
    pw_page.locator("#wf-query").fill(seed)
    pw_page.locator("#wf-search-btn").click()
    expect(pw_page.locator("#wf-status")).to_have_text(f"found:{seed}")
    expect(pw_page.locator("#wf-item-1")).to_have_text(f"Item 1: {seed}")

    pw_page.locator("#wf-query").fill("noop")
    pw_page.locator("#wf-search-btn").click()
    expect(pw_page.locator("#wf-status")).to_have_text(f"found:{seed}")
    expect(pw_page.locator("#wf-item-1")).to_have_text(f"Item 1: {seed}")

    pw_page.locator("#wf-query").fill("partial")
    pw_page.locator("#wf-search-btn").click()
    expect(pw_page.locator("#wf-status")).to_have_text("partial-ok")
    expect(pw_page.locator("#wf-item-1")).to_have_text(f"Item 1: {seed}")


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_inventory_filter_and_reset(pw_page: Page, dash_server_url: str, idx: int) -> None:
    warehouse, threshold = INVENTORY_CASES[idx % len(INVENTORY_CASES)]
    count = expected_inventory_count(warehouse, threshold)
    pw_page.goto(f"{dash_server_url}/inventory")
    expect(pw_page.locator("#inv-table-summary")).to_have_text(
        expected_inventory_summary("west", 50)
    )
    pw_select_dropdown(pw_page, "inv-warehouse", warehouse)
    pw_page.locator("#inv-threshold").fill(str(threshold))
    pw_page.locator("#inv-apply-btn").click()
    expect(pw_page.locator("#inv-table-summary")).to_have_text(
        expected_inventory_summary(warehouse, threshold)
    )
    expect(pw_page.locator("#inv-rows > div")).to_have_count(count)
    pw_page.locator("#inv-reset-btn").click()
    expect(pw_page.locator("#inv-table-summary")).to_have_text(
        expected_inventory_summary("west", 50)
    )
    expect(pw_page.locator("#inv-threshold")).to_have_value("50")


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_multipage_navigation_and_shell_store(
    pw_page: Page, dash_server_url: str, idx: int
) -> None:
    region = REGIONS[idx % len(REGIONS)]
    metric = METRICS[idx % len(METRICS)]
    _, _, status = expected_overview(region)
    pw_page.goto(dash_server_url)
    pw_select_dropdown(pw_page, "overview-region", region)
    expect(pw_page.locator("#kpi-status")).to_have_text(status)
    pw_page.locator("#nav-analytics").click()
    pw_select_dropdown(pw_page, "analytics-metric", metric)
    expect(pw_page.locator("#analytics-summary")).to_have_text(
        expected_analytics_summary(metric, "all", 12)
    )
    pw_page.locator("#nav-inventory").click()
    expect(pw_page.locator("#inv-table-summary")).to_have_text(
        expected_inventory_summary("west", 50)
    )
