"""The daemon: `dij serve` keeps the app warm; commands auto-attach."""

import json
import os
from collections.abc import Iterator
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

import pytest
from test_cli import APP, assert_golden, run_dij

from dash_interaction_json import cli, daemon
from dash_interaction_json.daemon import Command, Request


def run(*argv: str) -> tuple[int, str]:
    out = StringIO()
    with redirect_stdout(out), redirect_stderr(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


@pytest.fixture()
def daemon_up(tmp_path, monkeypatch) -> Iterator[None]:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert cli.main(["serve", "--app", APP]) == 0
    try:
        yield
    finally:
        assert cli.main(["serve", "--stop", "--app", APP]) == 0


class TestServeLifecycle:
    def test_start_ping_status_stop(self, tmp_path, monkeypatch):
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        assert cli.main(["serve", "--app", APP]) == 0
        conn = daemon.try_connect(APP)
        assert conn is not None
        pong = conn.call(Request(command=Command.PING))
        assert pong.error is None
        assert isinstance(pong.result, dict)
        assert pong.result["app_spec"] == APP
        assert pong.result["fingerprint"] == daemon.source_fingerprint(APP)
        code, out = run("serve", "--status", "--app", APP)
        assert code == 0
        assert json.loads(out)["pid"] > 0
        assert cli.main(["serve", "--stop", "--app", APP]) == 0
        assert daemon.try_connect(APP) is None
        assert not daemon.state_path(APP).exists()

    def test_start_twice_says_already_running(self, daemon_up, capsys):
        assert cli.main(["serve", "--app", APP]) == 0
        assert "already running" in capsys.readouterr().out

    def test_stop_without_daemon_fails(self, tmp_path, monkeypatch):
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        assert cli.main(["serve", "--stop", "--app", APP]) == 1


class TestAutoAttach:
    def test_snapshot_matches_golden(self, daemon_up):
        code, out = run_dij("snapshot", "--path", "/counter", "--app", APP)
        assert code == 0
        assert_golden("snapshot_counter_tree.json", out)

    def test_pages_works_via_daemon(self, daemon_up):
        assert json.loads(run_dij("pages", "--app", APP)[1]) == ["/", "/counter", "/data"]

    def test_without_daemon_notices_and_runs_in_process(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        code, out = run_dij("snapshot", "--path", "/counter", "--app", APP)
        assert code == 0 and '"counter-btn"' in out
        assert "no daemon" in capsys.readouterr().err


class TestSessionState:
    def test_set_sticks_and_snapshot_reflects_it(self, daemon_up):
        run_dij("set", "counter-btn.n_clicks=1", "--app", APP)
        tree = json.loads(run_dij("snapshot", "--path", "/counter", "--app", APP)[1])
        assert tree["children"][2]["n_clicks"] == 1
        assert tree["children"][3]["text"] == "Clicks: 1"
        assert json.loads(run_dij("session", "--app", APP)[1]) == {
            "counter-btn.n_clicks": 1,
            "counter-output.children": "Clicks: 1",
        }

    def test_invoke_uses_remembered_values(self, daemon_up):
        run_dij("set", "counter-btn.n_clicks=2", "--app", APP)
        out = json.loads(
            run_dij("invoke", "--output", "counter-output.children", "--app", APP)[1]
        )
        assert out == {"counter-output": {"children": "Clicks: 2"}}

    def test_reset_returns_to_layout_values(self, daemon_up):
        run_dij("set", "data-dropdown.value=margin", "--app", APP)
        run_dij("session", "reset", "--app", APP)
        assert json.loads(run_dij("session", "--app", APP)[1]) == {}
        tree = json.loads(run_dij("snapshot", "--path", "/data", "--app", APP)[1])
        assert tree["children"][2]["value"] == "growth"


class TestErrors:
    def test_explore_leaves_session_untouched(self, daemon_up):
        run_dij("explore", "data-dropdown.value", "--app", APP)
        assert json.loads(run_dij("session", "--app", APP)[1]) == {}

    def test_callback_error_is_reported_and_daemon_survives(self, daemon_up):
        code, out = run("invoke", "--output", "no-such-output", "--app", APP)
        assert code == 1 and "no callback found" in out
        assert daemon.try_connect(APP) is not None

    def test_bad_request_gets_400(self, daemon_up):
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
    def test_source_change_reloads_and_resets_session(self, tmp_path, monkeypatch):
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        app_file = tmp_path / "app.py"
        app_file.write_text(SIMPLE_APP_V1)
        spec = str(app_file)
        assert cli.main(["serve", "--app", spec]) == 0
        try:
            conn = daemon.try_connect(spec)
            assert conn is not None
            before_pong = conn.call(Request(command=Command.PING))
            assert isinstance(before_pong.result, dict)
            before = before_pong.result["fingerprint"]
            conn.call(Request(command=Command.SET, spec="btn.n_clicks=1"))
            app_file.write_text(SIMPLE_APP_V2)
            stat = app_file.stat()
            os.utime(app_file, ns=(stat.st_mtime_ns + 1_000_000,) * 2)
            pong = conn.call(Request(command=Command.PING))
            assert pong.reloaded is True
            assert isinstance(pong.result, dict)
            assert pong.result["fingerprint"] != before
            assert conn.call(Request(command=Command.SESSION)).result == {}
        finally:
            assert cli.main(["serve", "--stop", "--app", spec]) == 0
