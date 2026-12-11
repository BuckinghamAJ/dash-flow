"""Pattern-matching (`MATCH`, `ALL`, `ALLSMALLER`) benchmark suite using Playwright."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from benchmarks.suites.helpers import (
    PATTERN_CASES,
    bench_scale,
    css_id,
    expected_pm_summary,
    pm_id,
    pw_select_dropdown,
)

TOTAL_CASES = list(range(len(PATTERN_CASES) * bench_scale()))


@pytest.mark.parametrize("idx", TOTAL_CASES)
def test_pattern_matching_workflow(pw_page: Page, dash_server_url: str, idx: int) -> None:
    r0, r1 = PATTERN_CASES[idx % len(PATTERN_CASES)]
    pw_page.goto(f"{dash_server_url}/filters")
    expect(pw_page.locator(css_id(pm_id("pm-label", 0)))).to_have_text("Rule 0: na")
    expect(pw_page.locator(css_id(pm_id("pm-prior", 0)))).to_have_text("prior: none")
    expect(pw_page.locator(css_id(pm_id("pm-prior", 1)))).to_have_text("prior: na")
    expect(pw_page.locator(css_id(pm_id("pm-prior", 2)))).to_have_text("prior: na, eu")
    expect(pw_page.locator("#pm-summary")).to_have_text(expected_pm_summary(("na", "eu", "apac")))

    pw_select_dropdown(pw_page, pm_id("pm-region", 0), r0)
    expect(pw_page.locator(css_id(pm_id("pm-label", 0)))).to_have_text(f"Rule 0: {r0}")
    expect(pw_page.locator(css_id(pm_id("pm-prior", 1)))).to_have_text(f"prior: {r0}")
    expect(pw_page.locator(css_id(pm_id("pm-prior", 2)))).to_have_text(f"prior: {r0}, eu")
    expect(pw_page.locator("#pm-summary")).to_have_text(expected_pm_summary((r0, "eu", "apac")))

    pw_page.locator("#pm-add-btn").click()
    expect(pw_page.locator(css_id(pm_id("pm-row", 3)))).to_be_visible()
    expect(pw_page.locator(css_id(pm_id("pm-label", 3)))).to_have_text("Rule 3: latam")
    expect(pw_page.locator(css_id(pm_id("pm-prior", 3)))).to_have_text(f"prior: {r0}, eu, apac")
    expect(pw_page.locator("#pm-summary")).to_have_text(
        expected_pm_summary((r0, "eu", "apac", "latam"))
    )

    pw_select_dropdown(pw_page, pm_id("pm-region", 1), r1)
    expect(pw_page.locator(css_id(pm_id("pm-label", 1)))).to_have_text(f"Rule 1: {r1}")
    expect(pw_page.locator(css_id(pm_id("pm-prior", 3)))).to_have_text(f"prior: {r0}, {r1}, apac")
    expect(pw_page.locator("#pm-summary")).to_have_text(
        expected_pm_summary((r0, r1, "apac", "latam"))
    )

    pw_page.locator("#pm-reset-btn").click()
    expect(pw_page.locator("#pm-summary")).to_have_text(
        expected_pm_summary(("na", "na", "na", "na"))
    )
    expect(pw_page.locator(css_id(pm_id("pm-label", 3)))).to_have_text("Rule 3: na")
    expect(pw_page.locator(css_id(pm_id("pm-prior", 3)))).to_have_text("prior: na, na, na")

    pw_page.locator("#pm-remove-btn").click()
    expect(pw_page.locator(css_id(pm_id("pm-row", 3)))).to_have_count(0)
    expect(pw_page.locator("#pm-summary")).to_have_text(expected_pm_summary(("na", "na", "na")))
