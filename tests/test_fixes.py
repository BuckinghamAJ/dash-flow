"""Regression tests for bugs and edge cases."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

import dash
import pytest
from dash import Input, Output, dcc, html

from dash_flow.client import AppClient, HttpResult, from_app
from dash_flow.errors import TransportError
from dash_flow.inspect import callback_map
from dash_flow.layout import NodeView, snapshot
from dash_flow.parse import JsonObj


def test_snapshot_preserves_dict_style_dropdown_options() -> None:
    app = dash.Dash("dict_options")
    app.layout = html.Div(
        [
            dcc.Dropdown(
                id="metric-dd",
                value="growth",
                options=[
                    {"label": "Revenue Growth", "value": "growth"},
                    {"label": "Profit Margin", "value": "margin"},
                ],
            )
        ]
    )
    client = from_app(app)
    view = snapshot(client.page_layout("/"), client.callbacks())
    assert isinstance(view, NodeView)
    assert isinstance(view.children, list)
    dd = view.children[0]
    assert isinstance(dd, NodeView)
    assert dd.props["options"] == ["growth", "margin"]


@dataclass
class _StubTransport:
    responses: dict[str, HttpResult]

    def get(self, path: str) -> HttpResult:
        return self.responses[path]

    def post(self, path: str, body: JsonObj) -> HttpResult:
        return self.responses[path]


def test_all_page_paths_deduplicates_root_in_http_mode() -> None:
    layout = {
        "type": "Div",
        "namespace": "dash_html_components",
        "props": {
            "children": [
                {"type": "A", "namespace": "dash_html_components", "props": {"href": "/"}},
                {"type": "A", "namespace": "dash_html_components", "props": {"href": "/about"}},
            ]
        },
    }
    transport = _StubTransport(
        responses={
            "/_dash-dependencies": HttpResult(200, b"[]"),
            "/_dash-layout?path=/": HttpResult(200, json.dumps(layout).encode()),
            "/_dash-layout?path=/about": HttpResult(200, json.dumps(layout).encode()),
        }
    )
    paths = AppClient(transport=transport).all_page_paths()
    assert paths == ("/", "/about")


def test_all_page_paths_raises_when_root_fails() -> None:
    transport = _StubTransport(
        responses={
            "/_dash-dependencies": HttpResult(200, b"[]"),
            "/_dash-layout?path=/": HttpResult(500, b'{"error": "root broken"}'),
        }
    )
    with pytest.raises(TransportError, match="500"):
        AppClient(transport=transport).all_page_paths()


def test_all_page_paths_warns_and_skips_unreachable_non_root_link(
    caplog: pytest.LogCaptureFixture,
) -> None:
    layout = {
        "type": "Div",
        "namespace": "dash_html_components",
        "props": {
            "children": [
                {"type": "A", "namespace": "dash_html_components", "props": {"href": "/broken"}},
            ]
        },
    }
    transport = _StubTransport(
        responses={
            "/_dash-dependencies": HttpResult(200, b"[]"),
            "/_dash-layout?path=/": HttpResult(200, json.dumps(layout).encode()),
            "/_dash-layout?path=/broken": HttpResult(404, b'{"error": "not found"}'),
        }
    )
    with caplog.at_level(logging.WARNING):
        paths = AppClient(transport=transport).all_page_paths()
    assert paths == ("/",)
    assert any(
        record.levelno == logging.WARNING and "/broken" in record.message
        for record in caplog.records
    )


def test_page_layout_surfaces_transport_errors() -> None:
    transport = _StubTransport(
        responses={
            "/_dash-dependencies": HttpResult(500, b'{"error": "boom"}'),
        }
    )
    with pytest.raises(TransportError, match="500"):
        AppClient(transport=transport).page_layout("/")


def test_callback_map_is_deterministically_sorted() -> None:
    app = dash.Dash("sorted_callbacks")
    app.layout = html.Div(
        [
            html.Button("Z", id="z-btn", n_clicks=0),
            html.Button("A", id="a-btn", n_clicks=0),
            html.Div(id="z-out"),
            html.Div(id="a-out"),
        ]
    )

    @app.callback(Output("z-out", "children"), Input("z-btn", "n_clicks"))
    def on_z(n: int) -> str:
        return str(n)

    @app.callback(Output("a-out", "children"), Input("a-btn", "n_clicks"))
    def on_a(n: int) -> str:
        return str(n)

    assert [summary.output for summary in callback_map(from_app(app))] == [
        "a-out.children",
        "z-out.children",
    ]
