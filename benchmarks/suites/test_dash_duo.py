"""Dash official dash[testing] (dash_duo / Selenium) workflow benchmark suite."""

from __future__ import annotations

import pytest
from dash.testing.composite import DashComposite
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from benchmarks.app.app import app
from benchmarks.suites.helpers import (
    INVENTORY_CASES,
    METRICS,
    QUERIES,
    REGIONS,
    SEGMENTS,
    bench_scale,
    duo_select_dropdown,
    duo_select_radio,
    expected_analytics_summary,
    expected_analytics_title,
    expected_inventory_count,
    expected_inventory_summary,
    expected_overview,
)

SCALE_INDICES = list(range(bench_scale()))


def _set_input_value(dash_duo: DashComposite, selector: str, value: str) -> None:
    el = dash_duo.wait_for_element(selector)
    dash_duo.clear_input(el)
    el.send_keys(value)


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_overview_initial_and_region_switch(dash_duo: DashComposite, idx: int) -> None:
    region = REGIONS[idx % len(REGIONS)]
    rev, orders, status = expected_overview(region)
    dash_duo.start_server(app)
    dash_duo.wait_for_text_to_equal("#kpi-revenue", "$4.82M")
    dash_duo.wait_for_text_to_equal("#kpi-orders", "18,420")
    duo_select_dropdown(dash_duo, "overview-region", region)
    dash_duo.wait_for_text_to_equal("#kpi-revenue", rev)
    dash_duo.wait_for_text_to_equal("#kpi-orders", orders)
    dash_duo.wait_for_text_to_equal("#kpi-status", status)


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_analytics_cascade_and_chart_render(dash_duo: DashComposite, idx: int) -> None:
    metric = METRICS[idx % len(METRICS)]
    segment = SEGMENTS[idx % len(SEGMENTS)]
    dash_duo.start_server(app)
    dash_duo.wait_for_element("#nav-analytics").click()
    dash_duo.wait_for_text_to_equal(
        "#analytics-summary", expected_analytics_summary("revenue", "all", 12)
    )
    duo_select_dropdown(dash_duo, "analytics-metric", metric)
    duo_select_radio(dash_duo, "analytics-segment", segment)
    dash_duo.wait_for_text_to_equal(
        "#analytics-summary", expected_analytics_summary(metric, segment, 12)
    )
    dash_duo.wait_for_text_to_equal(
        "#analytics-chart .gtitle", expected_analytics_title(metric, segment)
    )
    WebDriverWait(dash_duo.driver, 10).until(
        lambda d: (
            len(d.find_elements(By.CSS_SELECTOR, "#analytics-chart .scatterlayer .trace")) == 3
        )
    )


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_workflow_dynamic_children(dash_duo: DashComposite, idx: int) -> None:
    query = f"{QUERIES[idx % len(QUERIES)]}-{idx}"
    dash_duo.start_server(app)
    dash_duo.wait_for_element("#nav-workflow").click()
    dash_duo.wait_for_element("#wf-query")
    assert len(dash_duo.find_elements("#wf-results-list")) == 0
    _set_input_value(dash_duo, "#wf-query", query)
    dash_duo.find_element("#wf-search-btn").click()
    dash_duo.wait_for_text_to_equal("#wf-status", f"found:{query}")
    dash_duo.wait_for_element("#wf-results-list")
    dash_duo.wait_for_text_to_equal("#wf-item-1", f"Item 1: {query}")
    dash_duo.wait_for_text_to_equal("#wf-item-2", f"Item 2: {query}")
    dash_duo.wait_for_text_to_equal("#wf-item-3", f"Item 3: {query}")


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_workflow_prevent_update_and_partial_no_update(dash_duo: DashComposite, idx: int) -> None:
    seed = f"seed-{idx}"
    dash_duo.start_server(app)
    dash_duo.wait_for_element("#nav-workflow").click()
    _set_input_value(dash_duo, "#wf-query", seed)
    dash_duo.find_element("#wf-search-btn").click()
    dash_duo.wait_for_text_to_equal("#wf-status", f"found:{seed}")
    dash_duo.wait_for_text_to_equal("#wf-item-1", f"Item 1: {seed}")

    _set_input_value(dash_duo, "#wf-query", "noop")
    dash_duo.find_element("#wf-search-btn").click()
    dash_duo.wait_for_text_to_equal("#wf-status", f"found:{seed}")
    dash_duo.wait_for_text_to_equal("#wf-item-1", f"Item 1: {seed}")

    _set_input_value(dash_duo, "#wf-query", "partial")
    dash_duo.find_element("#wf-search-btn").click()
    dash_duo.wait_for_text_to_equal("#wf-status", "partial-ok")
    dash_duo.wait_for_text_to_equal("#wf-item-1", f"Item 1: {seed}")


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_inventory_filter_and_reset(dash_duo: DashComposite, idx: int) -> None:
    warehouse, threshold = INVENTORY_CASES[idx % len(INVENTORY_CASES)]
    count = expected_inventory_count(warehouse, threshold)
    dash_duo.start_server(app)
    dash_duo.wait_for_element("#nav-inventory").click()
    dash_duo.wait_for_text_to_equal("#inv-table-summary", expected_inventory_summary("west", 50))
    duo_select_dropdown(dash_duo, "inv-warehouse", warehouse)
    _set_input_value(dash_duo, "#inv-threshold", str(threshold))
    dash_duo.find_element("#inv-apply-btn").click()
    dash_duo.wait_for_text_to_equal(
        "#inv-table-summary", expected_inventory_summary(warehouse, threshold)
    )
    WebDriverWait(dash_duo.driver, 10).until(
        lambda d: len(d.find_elements(By.CSS_SELECTOR, "#inv-rows > div")) == count
    )
    dash_duo.find_element("#inv-reset-btn").click()
    dash_duo.wait_for_text_to_equal("#inv-table-summary", expected_inventory_summary("west", 50))
    WebDriverWait(dash_duo.driver, 10).until(
        lambda d: d.find_element(By.CSS_SELECTOR, "#inv-threshold").get_attribute("value") == "50"
    )


@pytest.mark.parametrize("idx", SCALE_INDICES)
def test_multipage_navigation_and_shell_store(dash_duo: DashComposite, idx: int) -> None:
    region = REGIONS[idx % len(REGIONS)]
    metric = METRICS[idx % len(METRICS)]
    _, _, status = expected_overview(region)
    dash_duo.start_server(app)
    dash_duo.wait_for_element("#overview-region")
    duo_select_dropdown(dash_duo, "overview-region", region)
    dash_duo.wait_for_text_to_equal("#kpi-status", status)
    dash_duo.find_element("#nav-analytics").click()
    duo_select_dropdown(dash_duo, "analytics-metric", metric)
    dash_duo.wait_for_text_to_equal(
        "#analytics-summary", expected_analytics_summary(metric, "all", 12)
    )
    dash_duo.find_element("#nav-inventory").click()
    dash_duo.wait_for_text_to_equal("#inv-table-summary", expected_inventory_summary("west", 50))
