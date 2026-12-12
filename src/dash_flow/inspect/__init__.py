"""Read-only app inspection: callback summaries and structural health checks."""

from dash_flow.inspect.callbacks import CallbackSummary, callback_map
from dash_flow.inspect.health import Check, CheckStatus, PageLayouts, has_failures, run_checks

__all__ = [
    "CallbackSummary",
    "Check",
    "CheckStatus",
    "PageLayouts",
    "callback_map",
    "has_failures",
    "run_checks",
]
