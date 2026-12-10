"""Dense Plotly figure benchmark (500 pts x 3 traces, 6 updates) using Playwright."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from benchmarks.suites.helpers import (
    DENSE_CASES,
    expected_analytics_summary,
    expected_analytics_title,
    pw_select_dropdown,
    pw_select_radio,
)


@pytest.mark.parametrize(("metric", "segment"), DENSE_CASES)
def test_dense_chart_update(pw_page: Page, dash_server_url: str, metric: str, segment: str) -> None:
    pw_page.goto(f"{dash_server_url}/analytics")
    pw_select_dropdown(pw_page, "analytics-density", "dense")
    pw_select_dropdown(pw_page, "analytics-metric", metric)
    pw_select_radio(pw_page, "analytics-segment", segment)
    expect(pw_page.locator("#analytics-summary")).to_have_text(
        expected_analytics_summary(metric, segment, 500)
    )
    expect(pw_page.locator("#analytics-chart .gtitle")).to_have_text(
        expected_analytics_title(metric, segment)
    )
    expect(pw_page.locator("#analytics-chart .scatterlayer .trace")).to_have_count(3)
