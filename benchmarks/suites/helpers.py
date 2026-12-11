"""Shared test cases, expected values, and browser interaction helpers."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from benchmarks.app.data import CATALOG, METRIC_LABELS, REGION_METRICS

if TYPE_CHECKING:
    from dash.testing.composite import DashComposite
    from playwright.sync_api import Page

REGIONS = ("na", "eu", "apac")
METRICS = ("latency", "conversion", "revenue")
SEGMENTS = ("enterprise", "smb", "all")
QUERIES = ("alpha", "beta", "gamma")
INVENTORY_CASES = (("east", 40), ("central", 70), ("east", 75), ("central", 35))
DENSE_CASES = (
    ("revenue", "all"),
    ("latency", "enterprise"),
    ("conversion", "smb"),
    ("revenue", "enterprise"),
    ("latency", "smb"),
    ("conversion", "all"),
)
PATTERN_CASES: tuple[tuple[str, str], ...] = (
    ("latam", "apac"),
    ("eu", "latam"),
    ("apac", "na"),
    ("latam", "na"),
    ("eu", "apac"),
    ("apac", "latam"),
)


def bench_scale() -> int:
    raw = os.environ.get("BENCH_SCALE", "1")
    scale = int(raw)
    if scale < 1:
        raise ValueError(f"BENCH_SCALE must be >= 1, got {scale}")
    return scale


def expected_overview(region: str) -> tuple[str, str, str]:
    return REGION_METRICS[region]


def expected_analytics_summary(metric: str, segment: str, points: int) -> str:
    return f"metric={metric} | segment={segment} | points={points}"


def expected_analytics_title(metric: str, segment: str) -> str:
    return f"{METRIC_LABELS[metric]} ({segment})"


def expected_inventory_count(warehouse: str, threshold: int) -> int:
    return sum(1 for _, wh, stock in CATALOG if wh == warehouse and stock <= threshold)


def expected_inventory_summary(warehouse: str, threshold: int) -> str:
    count = expected_inventory_count(warehouse, threshold)
    return f"warehouse={warehouse} | threshold={threshold} | matches={count}"


def pm_id(comp_type: str, index: int) -> str:
    return f'{{"index":{index},"type":"{comp_type}"}}'


def css_id(component_id: str) -> str:
    if component_id.startswith("{"):
        return f"[id='{component_id}']"
    return f"#{component_id}"


def expected_pm_summary(values: tuple[str, ...]) -> str:
    parts = ", ".join(f"{idx}={val}" for idx, val in enumerate(values))
    return f"Rules ({len(values)}): {parts}"


def pw_select_dropdown(page: Page, dropdown_id: str, value: str) -> None:
    page.locator(css_id(dropdown_id)).click()
    options = page.locator(".dash-dropdown-options")
    option = options.locator(f"label.dash-dropdown-option:has(input[value='{value}'])")
    option.wait_for(state="visible")
    option.click()
    if options.is_visible():
        page.keyboard.press("Escape")
    options.wait_for(state="hidden")


def pw_select_radio(page: Page, radio_id: str, value: str) -> None:
    page.locator(f"#{radio_id} label:has(input[value='{value}'])").click()


def duo_select_dropdown(dash_duo: DashComposite, dropdown_id: str, value: str) -> None:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    dash_duo.wait_for_element(css_id(dropdown_id)).click()
    selector = f"div.dash-dropdown-options label.dash-dropdown-option input[value='{value}']"
    wait = WebDriverWait(dash_duo.driver, 10)
    option_input = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, selector)))
    option_label = option_input.find_element(By.XPATH, "./ancestor::label[1]")
    wait.until(lambda _d: option_label.is_displayed())
    option_label.click()
    if dash_duo.driver.find_elements(By.CSS_SELECTOR, "div.dash-dropdown-options"):
        dash_duo.driver.switch_to.active_element.send_keys(Keys.ESCAPE)
    wait.until(EC.invisibility_of_element_located((By.CSS_SELECTOR, "div.dash-dropdown-options")))


def duo_select_radio(dash_duo: DashComposite, radio_id: str, value: str) -> None:
    from selenium.webdriver.common.by import By

    option_input = dash_duo.wait_for_element(f"#{radio_id} input[value='{value}']")
    option_input.find_element(By.XPATH, "./ancestor::label[1]").click()
