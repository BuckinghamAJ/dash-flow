"""Regression tests for bugs and performance issues found during the quality audit."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

import dash
import pytest
from dash import Input, Output, html

from dash_flow import cli, daemon
from dash_flow.callbacks import callback_map
from dash_flow.errors import TransportError
from dash_flow.invoke import explore
from dash_flow.layout import NodeView, snapshot
from dash_flow.load import AppSession, HttpResult, InProcessTransport, from_app, load_app
from dash_flow.models import ComponentId, ComponentNode, JsonObj


def test_snapshot_preserves_dict_style_dropdown_options() -> None:
    node = ComponentNode(
        type="Dropdown",
        namespace="dash_core_components",
        id=ComponentId("metric-dd"),
        props={
            "value": "growth",
            "options": [
                {"label": "Revenue Growth", "value": "growth"},
                {"label": "Profit Margin", "value": "margin"},
            ],
        },
    )
    view = snapshot(node, [])
    assert isinstance(view, NodeView)
    assert view.props["options"] == ["growth", "margin"]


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
    paths = AppSession(client=transport).all_page_paths()
    assert paths == ["/", "/about"]


def test_all_page_paths_raises_when_root_fails() -> None:
    transport = _StubTransport(
        responses={
            "/_dash-dependencies": HttpResult(200, b"[]"),
            "/_dash-layout?path=/": HttpResult(500, b'{"error": "root broken"}'),
        }
    )
    with pytest.raises(TransportError, match="500"):
        AppSession(client=transport).all_page_paths()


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
        paths = AppSession(client=transport).all_page_paths()
    assert paths == ["/"]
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
        AppSession(client=transport).page_layout("/")


@dataclass
class _CountingTransport:
    inner: InProcessTransport
    posts: list[str] = field(default_factory=list)

    def get(self, path: str) -> HttpResult:
        return self.inner.get(path)

    def post(self, path: str, body: JsonObj) -> HttpResult:
        self.posts.append(str(body.get("output", "")))
        return self.inner.post(path, body)


def test_explore_crawls_pages_once_not_per_option() -> None:
    app = load_app("examples.app:app")
    transport = _CountingTransport(InProcessTransport(app.server.test_client()))
    sess = AppSession(client=transport, app=app)

    results = explore(sess, "data-dropdown.value")
    assert len(results) == 2

    # 4 pages crawled once (4 nav callbacks) + 2 dropdown options (2 graph callbacks) = 6 total.
    nav_calls = [out for out in transport.posts if "_pages_content" in out]
    graph_calls = [out for out in transport.posts if "data-graph.figure" in out]
    assert len(nav_calls) == 4
    assert len(graph_calls) == 2


def test_daemon_writes_log_file_instead_of_unread_pipe(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    app_spec = "examples.app:app"
    assert cli.main(["serve", "--app", app_spec]) == 0
    try:
        assert daemon.log_path(app_spec).exists()
    finally:
        assert cli.main(["serve", "--stop", "--app", app_spec]) == 0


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
