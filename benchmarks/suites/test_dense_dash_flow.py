"""Dense Plotly figure benchmark (500 pts x 3 traces, 6 updates) using dash-flow."""

from __future__ import annotations

import pytest

from benchmarks.app.app import app
from benchmarks.suites.helpers import (
    DENSE_CASES,
    expected_analytics_summary,
    expected_analytics_title,
)
from dash_flow.testing import DashFlowFactory, expect, goto, matches, set_prop


@pytest.mark.parametrize(("metric", "segment"), DENSE_CASES)
def test_dense_chart_update(dash_flow: DashFlowFactory, metric: str, segment: str) -> None:
    (
        dash_flow(app)
        | goto("/analytics")
        | set_prop("analytics-density.value", "dense")
        | set_prop("analytics-metric.value", metric)
        | set_prop("analytics-segment.value", segment)
        | expect("analytics-summary.children", expected_analytics_summary(metric, segment, 500))
        | expect(
            "analytics-chart.figure.layout.title.text", expected_analytics_title(metric, segment)
        )
        | expect(
            "analytics-chart.figure.data",
            matches(
                lambda data: (
                    isinstance(data, list)
                    and len(data) == 3
                    and all(
                        isinstance(trace, dict)
                        and isinstance(trace.get("y"), list)
                        and len(trace["y"]) == 500
                        for trace in data
                    )
                ),
                "3 traces x 500 points",
            ),
        )
    )
