"""Pytest plugin providing the `dij_app` fixture."""

from __future__ import annotations

import dash
import pytest

from dash_interaction_json.errors import ParseError
from dash_interaction_json.load import AppSession
from dash_interaction_json.testing.flow import DijAppFactory, Flow, flow, flow_url


@pytest.fixture
def dij_app() -> DijAppFactory:
    """Create a fresh immutable `Flow` for testing a Dash app in pytest."""

    def _start(
        target: dash.Dash | str | AppSession | None = None,
        *,
        url: str | None = None,
        path: str = "/",
        run_initial: bool = True,
    ) -> Flow:
        if url is not None:
            if target is not None:
                raise ParseError("pass either target or url to dij_app, not both")
            return flow_url(url, path=path, run_initial=run_initial)
        if target is None:
            raise ParseError("dij_app requires an app, module spec, AppSession, or url=")
        return flow(target, path=path, run_initial=run_initial)

    return _start
