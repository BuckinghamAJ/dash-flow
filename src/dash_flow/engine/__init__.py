"""Headless Dash callback execution, cascading propagation, and option exploration."""

from __future__ import annotations

from dash_flow.engine.actions import (
    ExploreResult,
    SetResult,
    apply_change,
    explore,
    invoke,
    run_initial,
)
from dash_flow.engine.call import OutputChange, split_runnable_callbacks
from dash_flow.engine.cascade import MountDiff, is_state, is_trigger, triggered_callbacks

__all__ = [
    "ExploreResult",
    "MountDiff",
    "OutputChange",
    "SetResult",
    "apply_change",
    "explore",
    "invoke",
    "is_state",
    "is_trigger",
    "run_initial",
    "split_runnable_callbacks",
    "triggered_callbacks",
]
