"""Pattern-matching (`MATCH`, `ALL`, `ALLSMALLER`) benchmark suite using dash-flow."""

from __future__ import annotations

import pytest

from benchmarks.app.app import app
from benchmarks.suites.helpers import (
    PATTERN_CASES,
    bench_scale,
    expected_pm_summary,
    pm_id,
)
from dash_flow.testing import (
    DashFlowFactory,
    click,
    expect,
    expect_absent,
    expect_present,
    goto,
    set_prop,
)

TOTAL_CASES = list(range(len(PATTERN_CASES) * bench_scale()))


@pytest.mark.parametrize("idx", TOTAL_CASES)
def test_pattern_matching_workflow(dash_flow: DashFlowFactory, idx: int) -> None:
    r0, r1 = PATTERN_CASES[idx % len(PATTERN_CASES)]
    (
        dash_flow(app)
        | goto("/filters")
        | expect(f"{pm_id('pm-label', 0)}.children", "Rule 0: na")
        | expect(f"{pm_id('pm-prior', 0)}.children", "prior: none")
        | expect(f"{pm_id('pm-prior', 1)}.children", "prior: na")
        | expect(f"{pm_id('pm-prior', 2)}.children", "prior: na, eu")
        | expect("pm-summary.children", expected_pm_summary(("na", "eu", "apac")))
        | set_prop(f"{pm_id('pm-region', 0)}.value", r0)
        | expect(f"{pm_id('pm-label', 0)}.children", f"Rule 0: {r0}")
        | expect(f"{pm_id('pm-prior', 1)}.children", f"prior: {r0}")
        | expect(f"{pm_id('pm-prior', 2)}.children", f"prior: {r0}, eu")
        | expect("pm-summary.children", expected_pm_summary((r0, "eu", "apac")))
        | click("pm-add-btn")
        | expect_present(pm_id("pm-row", 3))
        | expect(f"{pm_id('pm-label', 3)}.children", "Rule 3: latam")
        | expect(f"{pm_id('pm-prior', 3)}.children", f"prior: {r0}, eu, apac")
        | expect("pm-summary.children", expected_pm_summary((r0, "eu", "apac", "latam")))
        | set_prop(f"{pm_id('pm-region', 1)}.value", r1)
        | expect(f"{pm_id('pm-label', 1)}.children", f"Rule 1: {r1}")
        | expect(f"{pm_id('pm-prior', 3)}.children", f"prior: {r0}, {r1}, apac")
        | expect("pm-summary.children", expected_pm_summary((r0, r1, "apac", "latam")))
        | click("pm-reset-btn")
        | expect("pm-summary.children", expected_pm_summary(("na", "na", "na", "na")))
        | expect(f"{pm_id('pm-label', 3)}.children", "Rule 3: na")
        | expect(f"{pm_id('pm-prior', 3)}.children", "prior: na, na, na")
        | click("pm-remove-btn")
        | expect_absent(pm_id("pm-row", 3))
        | expect("pm-summary.children", expected_pm_summary(("na", "na", "na")))
    )
