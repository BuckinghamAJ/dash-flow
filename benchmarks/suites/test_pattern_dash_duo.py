"""Pattern-matching (`MATCH`, `ALL`, `ALLSMALLER`) benchmark suite using dash_duo."""

from __future__ import annotations

import pytest
from dash.testing.composite import DashComposite
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from benchmarks.app.app import app
from benchmarks.suites.helpers import (
    PATTERN_CASES,
    bench_scale,
    css_id,
    duo_select_dropdown,
    expected_pm_summary,
    pm_id,
)

TOTAL_CASES = list(range(len(PATTERN_CASES) * bench_scale()))


@pytest.mark.parametrize("idx", TOTAL_CASES)
def test_pattern_matching_workflow(dash_duo: DashComposite, idx: int) -> None:
    r0, r1 = PATTERN_CASES[idx % len(PATTERN_CASES)]
    dash_duo.start_server(app)
    dash_duo.wait_for_element("#nav-filters").click()
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-label", 0)), "Rule 0: na")
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-prior", 0)), "prior: none")
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-prior", 1)), "prior: na")
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-prior", 2)), "prior: na, eu")
    dash_duo.wait_for_text_to_equal("#pm-summary", expected_pm_summary(("na", "eu", "apac")))

    duo_select_dropdown(dash_duo, pm_id("pm-region", 0), r0)
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-label", 0)), f"Rule 0: {r0}")
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-prior", 1)), f"prior: {r0}")
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-prior", 2)), f"prior: {r0}, eu")
    dash_duo.wait_for_text_to_equal("#pm-summary", expected_pm_summary((r0, "eu", "apac")))

    dash_duo.find_element("#pm-add-btn").click()
    dash_duo.wait_for_element(css_id(pm_id("pm-row", 3)))
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-label", 3)), "Rule 3: latam")
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-prior", 3)), f"prior: {r0}, eu, apac")
    dash_duo.wait_for_text_to_equal("#pm-summary", expected_pm_summary((r0, "eu", "apac", "latam")))

    duo_select_dropdown(dash_duo, pm_id("pm-region", 1), r1)
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-label", 1)), f"Rule 1: {r1}")
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-prior", 3)), f"prior: {r0}, {r1}, apac")
    dash_duo.wait_for_text_to_equal("#pm-summary", expected_pm_summary((r0, r1, "apac", "latam")))

    dash_duo.find_element("#pm-reset-btn").click()
    dash_duo.wait_for_text_to_equal("#pm-summary", expected_pm_summary(("na", "na", "na", "na")))
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-label", 3)), "Rule 3: na")
    dash_duo.wait_for_text_to_equal(css_id(pm_id("pm-prior", 3)), "prior: na, na, na")

    dash_duo.find_element("#pm-remove-btn").click()
    row3_selector = css_id(pm_id("pm-row", 3))
    WebDriverWait(dash_duo.driver, 10).until(
        lambda d: len(d.find_elements(By.CSS_SELECTOR, row3_selector)) == 0
    )
    dash_duo.wait_for_text_to_equal("#pm-summary", expected_pm_summary(("na", "na", "na")))
