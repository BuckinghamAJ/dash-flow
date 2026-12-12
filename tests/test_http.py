"""Attach mode: the same behavior over real HTTP to a running Dash server."""

from __future__ import annotations

import io
import json
import threading
from collections.abc import Iterator
from contextlib import redirect_stderr, redirect_stdout

import pytest
from test_cli import find_node_by_id, run_cli
from werkzeug.serving import make_server

from dash_flow import cli


def run_cli_with_errors(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


@pytest.fixture(scope="module")
def server_url() -> Iterator[str]:
    from examples.app import app

    server = make_server("127.0.0.1", 0, app.server)
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.05},
        daemon=True,
    )
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()


def test_snapshot_over_http(server_url: str) -> None:
    code, out = run_cli("snapshot", "--path", "/counter", "--url", server_url)
    assert code == 0
    tree = json.loads(out)
    btn = find_node_by_id(tree, "counter-btn")
    output = find_node_by_id(tree, "counter-output")
    assert btn is not None
    assert btn["n_clicks"] == 0
    assert output is not None
    assert output["text"] == "Clicks: 0"


def test_callbacks_over_http(server_url: str) -> None:
    code, out = run_cli("callbacks", "--url", server_url)
    assert code == 0
    callbacks = {item["output"]: item for item in json.loads(out)}
    assert "counter-output.children" in callbacks
    assert callbacks["data-graph.figure"]["input_values"] == {
        "data-dropdown.value": ["growth", "margin"]
    }


def test_invoke_over_http(server_url: str) -> None:
    code, out = run_cli(
        "invoke",
        "--output",
        "counter-output.children",
        "--set",
        "counter-btn.n_clicks=3",
        "--url",
        server_url,
    )
    assert code == 0
    assert json.loads(out) == {"counter-output": {"children": "Clicks: 3"}}


def test_url_env_var_is_honored(server_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DASH_FLOW_URL", server_url)
    code, out = run_cli("snapshot", "--path", "/counter")
    assert code == 0
    assert '"counter-btn"' in out


def test_app_and_url_are_mutually_exclusive(server_url: str) -> None:
    code, out = run_cli_with_errors("pages", "--app", "examples.app:app", "--url", server_url)
    assert code == 1
    assert "either" in out


def test_pages_over_http_errors_clearly(server_url: str) -> None:
    code, out = run_cli_with_errors("pages", "--url", server_url)
    assert code == 1
    assert "in-process" in out


def test_unreachable_server_errors_cleanly() -> None:
    code, out = run_cli_with_errors("snapshot", "--path", "/", "--url", "http://127.0.0.1:1")
    assert code == 1
    assert "cannot reach" in out
