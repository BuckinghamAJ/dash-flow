"""Typed domain exceptions for dash-flow."""

from __future__ import annotations


class DashFlowError(Exception):
    """Base error for all expected failures in dash-flow."""


class ConfigError(DashFlowError):
    """Invalid dash-flow configuration from environment or pyproject.toml."""


class AppLoadError(DashFlowError):
    """Failed to locate, import, or reload a Dash application."""


class TransportError(DashFlowError):
    """Failed to communicate with a Dash endpoint or server."""


class ParseError(DashFlowError):
    """Malformed Dash payload or invalid CLI/command specification."""


class CallbackNotFoundError(DashFlowError):
    """Requested callback output does not exist or is ambiguous."""


class CallbackNotRunnableError(DashFlowError):
    """Callback cannot be executed by dash-flow (e.g. clientside or pattern matching)."""


class OptionsNotFoundError(DashFlowError):
    """Component property has no known set of selectable options."""


class DaemonError(DashFlowError):
    """Failed to start, reach, or communicate with the dash-flow daemon."""


class CallbackCycleError(DashFlowError):
    """Cascading callbacks exceeded the maximum step limit."""


class FlowAssertionError(DashFlowError, AssertionError):
    """A flow assertion step failed."""
