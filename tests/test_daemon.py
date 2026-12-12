"""The daemon: `dash-flow serve` keeps the app up; commands auto-attach."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path

import pytest
from test_cli import APP, find_node_by_id, run_cli

from dash_flow import cli, daemon
from dash_flow.daemon import (
    Command,
    DaemonCommand,
    DaemonInfo,
    DaemonRequest,
    HttpDaemonConnection,
    ServeAction,
    SessionAction,
)


def run(*argv: str) -> tuple[int, str]:
    out = StringIO()
    with redirect_stdout(out), redirect_stderr(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


@pytest.fixture(scope="module")
def _shared_daemon(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    runtime_dir = tmp_path_factory.mktemp("dash-flow-daemon")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("XDG_RUNTIME_DIR", str(runtime_dir))
        assert run("serve", "--app", APP)[0] == 0
    try:
        yield runtime_dir
    finally:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("XDG_RUNTIME_DIR", str(runtime_dir))
            assert run("serve", "--stop", "--app", APP)[0] == 0


@pytest.fixture
def daemon_up(_shared_daemon: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(_shared_daemon))
    conn = daemon.try_connect(APP)
    assert conn is not None
    conn.call(DaemonRequest(command=Command.SESSION, session=SessionAction.RESET))


class TestServeLifecycle:
    def test_start_ping_status_stop(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        assert cli.main(["serve", "--app", APP]) == 0
        conn = daemon.try_connect(APP)
        assert conn is not None
        pong = conn.call(DaemonRequest(command=DaemonCommand.PING))
        assert pong.error is None
        assert isinstance(pong.result, dict)
        assert pong.result["app_target"] == APP
        assert pong.result["fingerprint"] == daemon.source_fingerprint(APP)
        code, out = run("serve", "--status", "--app", APP)
        assert code == 0
        assert json.loads(out)["pid"] > 0
        assert cli.main(["serve", "--stop", "--app", APP]) == 0
        assert daemon.try_connect(APP) is None
        assert not daemon.state_path(APP).exists()

    def test_start_twice_says_already_running(
        self, daemon_up: None, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cli.main(["serve", "--app", APP]) == 0
        assert "already running" in capsys.readouterr().out

    def test_stop_without_daemon_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        assert cli.main(["serve", "--stop", "--app", APP]) == 1

    def test_serve_start_rejects_windows_cleanly(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "platform", "win32")
        result = daemon.serve(APP, action=ServeAction.START)
        assert result.exit_code == 1
        assert result.stderr is not None
        assert "POSIX" in result.stderr


class TestAutoAttach:
    def test_snapshot_via_daemon(self, daemon_up: None) -> None:
        code, out = run_cli("snapshot", "--path", "/counter", "--app", APP)
        assert code == 0
        tree = json.loads(out)
        btn = find_node_by_id(tree, "counter-btn")
        output = find_node_by_id(tree, "counter-output")
        assert btn is not None
        assert btn["n_clicks"] == 0
        assert output is not None
        assert output["text"] == "Clicks: 0"

    def test_pages_works_via_daemon(self, daemon_up: None) -> None:
        assert json.loads(run_cli("pages", "--app", APP)[1]) == [
            "/",
            "/counter",
            "/data",
            "/filters",
        ]

    def test_without_daemon_notices_and_runs_in_process(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        code, out = run_cli("snapshot", "--path", "/counter", "--app", APP)
        assert code == 0
        assert '"counter-btn"' in out
        assert "no daemon" in capsys.readouterr().err

    def test_lost_daemon_connection_fails_loudly(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dead_conn = HttpDaemonConnection(
            DaemonInfo(
                app_target=APP,
                pid=999999,
                port=1,
                started_at=datetime.now(UTC),
                fingerprint="",
            )
        )
        monkeypatch.setattr(daemon, "try_connect", lambda _target: dead_conn)
        code = cli.main(["snapshot", "--path", "/counter", "--app", APP])
        assert code == 1
        assert "lost connection" in capsys.readouterr().err


class TestSessionState:
    def test_set_sticks_and_snapshot_reflects_it(self, daemon_up: None) -> None:
        run_cli("set", "counter-btn.n_clicks=1", "--app", APP)
        tree = json.loads(run_cli("snapshot", "--path", "/counter", "--app", APP)[1])
        btn = find_node_by_id(tree, "counter-btn")
        output = find_node_by_id(tree, "counter-output")
        assert btn is not None
        assert btn["n_clicks"] == 1
        assert output is not None
        assert output["text"] == "Clicks: 1"
        assert json.loads(run_cli("session", "--app", APP)[1]) == {
            "counter-btn.n_clicks": 1,
            "counter-output.children": "Clicks: 1",
        }

    def test_invoke_uses_remembered_values(self, daemon_up: None) -> None:
        run_cli("set", "counter-btn.n_clicks=2", "--app", APP)
        out = json.loads(run_cli("invoke", "--output", "counter-output.children", "--app", APP)[1])
        assert out == {"counter-output": {"children": "Clicks: 2"}}

    def test_reset_returns_to_layout_values(self, daemon_up: None) -> None:
        run_cli("set", "data-dropdown.value=margin", "--app", APP)
        run_cli("session", "reset", "--app", APP)
        assert json.loads(run_cli("session", "--app", APP)[1]) == {}
        tree = json.loads(run_cli("snapshot", "--path", "/data", "--app", APP)[1])
        dropdown = find_node_by_id(tree, "data-dropdown")
        assert dropdown is not None
        assert dropdown["value"] == "growth"


class TestErrors:
    def test_explore_leaves_session_untouched(self, daemon_up: None) -> None:
        run_cli("explore", "data-dropdown.value", "--app", APP)
        assert json.loads(run_cli("session", "--app", APP)[1]) == {}

    def test_callback_error_is_reported_and_daemon_survives(self, daemon_up: None) -> None:
        code, out = run("invoke", "--output", "no-such-output", "--app", APP)
        assert code == 1
        assert "no callback found" in out
        assert daemon.try_connect(APP) is not None

    def test_bad_request_gets_400(self, daemon_up: None) -> None:
        conn = daemon.try_connect(APP)
        assert conn is not None
        assert conn.post(b"{not json").status_code == 400


SIMPLE_APP_V1 = """
import dash
from dash import Input, Output, html

app = dash.Dash("simple")
app.layout = html.Div([html.Button("Add", id="btn", n_clicks=0), html.Div("Clicks: 0", id="out")])


@app.callback(Output("out", "children"), Input("btn", "n_clicks"))
def update(n_clicks):
    return f"Clicks: {n_clicks}"
"""

SIMPLE_APP_V2 = SIMPLE_APP_V1.replace('html.Button("Add"', 'html.Button("Add one"')


class TestReload:
    def test_source_change_reloads_and_resets_session(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        app_file = tmp_path / "app.py"
        app_file.write_text(SIMPLE_APP_V1)
        target = str(app_file)
        assert cli.main(["serve", "--app", target]) == 0
        try:
            conn = daemon.try_connect(target)
            assert conn is not None
            before_pong = conn.call(DaemonRequest(command=DaemonCommand.PING))
            assert isinstance(before_pong.result, dict)
            before = before_pong.result["fingerprint"]
            conn.call(DaemonRequest(command=Command.SET, prop_arg="btn.n_clicks=1"))
            app_file.write_text(SIMPLE_APP_V2)
            stat = app_file.stat()
            t_ns = stat.st_mtime_ns + 1_000_000
            os.utime(app_file, ns=(t_ns, t_ns))
            pong = conn.call(DaemonRequest(command=DaemonCommand.PING))
            assert pong.reloaded is True
            assert isinstance(pong.result, dict)
            assert pong.result["fingerprint"] != before
            assert conn.call(DaemonRequest(command=Command.SESSION)).result == {}
        finally:
            assert cli.main(["serve", "--stop", "--app", target]) == 0
