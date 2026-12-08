"""Typed domain exceptions for dash-interaction-json."""

from __future__ import annotations


class DijError(Exception):
    """Base error for all expected failures in dij."""


class AppLoadError(DijError):
    """Failed to locate, import, or reload a Dash application."""


class TransportError(DijError):
    """Failed to communicate with a Dash endpoint or server."""


class ParseError(DijError):
    """Malformed Dash payload or invalid CLI/command specification."""


class CallbackNotFoundError(DijError):
    """Requested callback output does not exist or is ambiguous."""


class CallbackNotRunnableError(DijError):
    """Callback cannot be executed by dij (e.g. clientside or pattern matching)."""


class OptionsNotFoundError(DijError):
    """Component property has no known set of selectable options."""


class DaemonError(DijError):
    """Failed to start, reach, or communicate with the dij daemon."""


class CallbackCycleError(DijError):
    """Cascading callbacks exceeded the maximum step limit."""


class FlowAssertionError(DijError, AssertionError):
    """A flow assertion step failed."""
