"""Dense Plotly figure benchmark (500 pts x 3 traces, 6 updates) using dash_duo."""

from __future__ import annotations

import pytest
from dash.testing.composite import DashComposite
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from benchmarks.app.app import app
from benchmarks.suites.helpers import (
    DENSE_CASES,
    duo_select_dropdown,
    duo_select_radio,
    expected_analytics_summary,
    expected_analytics_title,
)


@pytest.mark.parametrize(("metric", "segment"), DENSE_CASES)
def test_dense_chart_update(dash_duo: DashComposite, metric: str, segment: str) -> None:
    dash_duo.start_server(app)
    dash_duo.wait_for_element("#nav-analytics").click()
    dash_duo.wait_for_element("#analytics-density")
    duo_select_dropdown(dash_duo, "analytics-density", "dense")
    duo_select_dropdown(dash_duo, "analytics-metric", metric)
    duo_select_radio(dash_duo, "analytics-segment", segment)
    dash_duo.wait_for_text_to_equal(
        "#analytics-summary", expected_analytics_summary(metric, segment, 500)
    )
    dash_duo.wait_for_text_to_equal(
        "#analytics-chart .gtitle", expected_analytics_title(metric, segment)
    )
    WebDriverWait(dash_duo.driver, 10).until(
        lambda d: (
            len(d.find_elements(By.CSS_SELECTOR, "#analytics-chart .scatterlayer .trace")) == 3
        )
    )
