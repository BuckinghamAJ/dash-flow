"""Tests for centralized configuration, env/pyproject precedence, and CI ergonomics."""

from __future__ import annotations

import json
from pathlib import Path

import dash
import pytest
from dash import Input, Output, dcc, html
from test_cli import APP, run_cli

from dash_flow import cli
from dash_flow.arguments import Arguments
from dash_flow.config import Config
from dash_flow.daemon.protocol import Command
from dash_flow.errors import AppLoadError, CallbackCycleError, ConfigError, ParseError
from dash_flow.invoke import apply_set
from dash_flow.load import from_app, load_app
from dash_flow.testing import DashFlowFactory, expect


def test_config_defaults() -> None:
    cfg = Config.load()
    assert cfg.app is None
    assert cfg.url is None
    assert cfg.max_cascade_steps == 50
    assert cfg.http_timeout == 30.0
    assert cfg.daemon_startup_timeout == 15.0
    assert cfg.daemon_call_timeout == 300.0
    assert cfg.quiet is False
    assert cfg.health_strict is False
    assert cfg.compact is False


def test_pyproject_and_env_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[tool.dash-flow]\napp = "toml.app:app"\nmax_cascade_steps = 12\nhttp_timeout = 12.5\n',
        encoding="utf-8",
    )
    nested = tmp_path / "sub" / "pkg"
    nested.mkdir(parents=True)

    from_toml = Config.load(cwd=nested)
    assert from_toml.app == "toml.app:app"
    assert from_toml.max_cascade_steps == 12
    assert from_toml.http_timeout == 12.5

    monkeypatch.setenv("DASH_FLOW_APP", "env.app:app")
    monkeypatch.setenv("DASH_FLOW_MAX_CASCADE_STEPS", "75")
    monkeypatch.setenv("DASH_FLOW_DAEMON_STARTUP_TIMEOUT", "22.5")
    monkeypatch.setenv("DASH_FLOW_DAEMON_CALL_TIMEOUT", "120.0")
    from_env = Config.load(cwd=nested)
    assert from_env.app == "env.app:app"
    assert from_env.max_cascade_steps == 75
    assert from_env.http_timeout == 12.5
    assert from_env.daemon_startup_timeout == 22.5
    assert from_env.daemon_call_timeout == 120.0


@pytest.mark.parametrize(
    ("env_var", "bad_value"),
    [
        ("DASH_FLOW_MAX_CASCADE_STEPS", "0"),
        ("DASH_FLOW_MAX_CASCADE_STEPS", "-1"),
        ("DASH_FLOW_MAX_CASCADE_STEPS", "abc"),
        ("DASH_FLOW_HTTP_TIMEOUT", "0"),
        ("DASH_FLOW_DAEMON_STARTUP_TIMEOUT", "-5"),
        ("DASH_FLOW_DAEMON_CALL_TIMEOUT", "0"),
        ("DASH_FLOW_QUIET", "maybe"),
    ],
)
def test_invalid_env_raises_config_error(
    monkeypatch: pytest.MonkeyPatch, env_var: str, bad_value: str
) -> None:
    monkeypatch.setenv(env_var, bad_value)
    with pytest.raises(ConfigError):
        Config.load()


def test_unknown_pyproject_key_and_xdg_rejected(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[tool.dash-flow]\nnope = "x"\n', encoding="utf-8")
    with pytest.raises(ConfigError):
        Config.load(cwd=tmp_path)

    (tmp_path / "pyproject.toml").write_text(
        '[tool.dash-flow]\nxdg_runtime_dir = "/tmp/x"\n', encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="XDG_RUNTIME_DIR"):
        Config.load(cwd=tmp_path)


def test_max_cascade_steps_env_var_controls_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    app = dash.Dash("cascade_cfg")
    app.layout = html.Div(
        [
            dcc.Store(id="n0", data=0),
            dcc.Store(id="n1", data=0),
            dcc.Store(id="n2", data=0),
            html.Div("init", id="n3"),
        ]
    )

    @app.callback(Output("n1", "data"), Input("n0", "data"), prevent_initial_call=True)
    def s1(v: int) -> int:
        return v + 1

    @app.callback(Output("n2", "data"), Input("n1", "data"), prevent_initial_call=True)
    def s2(v: int) -> int:
        return v + 1

    @app.callback(Output("n3", "children"), Input("n2", "data"), prevent_initial_call=True)
    def s3(v: int) -> str:
        return f"done:{v}"

    sess = from_app(app)
    monkeypatch.setenv("DASH_FLOW_MAX_CASCADE_STEPS", "2")
    with pytest.raises(CallbackCycleError, match="exceeded 2 steps"):
        apply_set(sess, "n0.data=1")

    monkeypatch.setenv("DASH_FLOW_MAX_CASCADE_STEPS", "5")
    res = apply_set(sess, "n0.data=1")
    assert res.outputs[-1].after == "done:3"


def test_dash_flow_app_env_and_pyproject_work_with_cli_serve_and_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dash_flow: DashFlowFactory
) -> None:
    app_file = tmp_path / "my_app.py"
    app_file.write_text(
        "import dash\n"
        "from dash import html\n"
        "app = dash.Dash('cfg_app')\n"
        "app.layout = html.Div('hello-cfg', id='greeting')\n",
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.dash-flow]\napp = "{app_file}"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    # Zero-arg dash_flow() picks up [tool.dash-flow].app
    dash_flow() | expect("greeting.children", "hello-cfg")

    # CLI without --app picks up [tool.dash-flow].app
    code, out = run_cli("snapshot")
    assert code == 0
    assert "hello-cfg" in out

    app_file_2 = tmp_path / "app2.py"
    app_file_2.write_text(
        "import dash\n"
        "from dash import html\n"
        "app = dash.Dash('cfg_app_2')\n"
        "app.layout = html.Div('from-env-app', id='env-greeting')\n",
        encoding="utf-8",
    )

    # DASH_FLOW_APP overrides pyproject.toml
    monkeypatch.setenv("DASH_FLOW_APP", str(app_file_2))
    dash_flow() | expect("env-greeting.children", "from-env-app")

    # Serve uses DASH_FLOW_APP without passing --app
    assert cli.main(["serve"]) == 0
    try:
        code, snap_out = run_cli("snapshot")
        assert code == 0
        assert "from-env-app" in snap_out
    finally:
        assert cli.main(["serve", "--stop"]) == 0


def test_cli_app_overrides_configured_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DASH_FLOW_URL", "http://127.0.0.1:1")
    code, out = run_cli("pages", "--app", APP)
    assert code == 0
    assert json.loads(out) == ["/", "/counter", "/data", "/filters"]


def test_quiet_flag_and_env_suppress_notice_but_keep_errors(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    code, _out = run_cli("-q", "pages", "--app", APP)
    assert code == 0
    assert capsys.readouterr().err == ""

    monkeypatch.setenv("DASH_FLOW_QUIET", "1")
    code, _out = run_cli("pages", "--app", APP)
    assert code == 0
    assert capsys.readouterr().err == ""

    err_code, _out = run_cli("--quiet", "invoke", "--output", "missing.children", "--app", APP)
    assert err_code == 1
    assert "error:" in capsys.readouterr().err


def test_health_strict_treats_warnings_as_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    code, out = run_cli("health", "--app", APP)
    assert code == 0
    assert json.loads(out)["ok"] is True

    strict_code, strict_out = run_cli("health", "--strict", "--app", APP)
    assert strict_code == 1
    assert json.loads(strict_out)["ok"] is False

    monkeypatch.setenv("DASH_FLOW_HEALTH_STRICT", "true")
    env_code, env_out = run_cli("health", "--app", APP)
    assert env_code == 1
    assert json.loads(env_out)["ok"] is False


def test_compact_flag_and_env_output_single_line_json(monkeypatch: pytest.MonkeyPatch) -> None:
    code, out = run_cli("--compact", "pages", "--app", APP)
    assert code == 0
    assert out == '["/","/counter","/data","/filters"]\n'

    monkeypatch.setenv("DASH_FLOW_COMPACT", "1")
    env_code, env_out = run_cli("pages", "--app", APP)
    assert env_code == 0
    assert env_out == '["/","/counter","/data","/filters"]\n'


def test_arguments_from_cli_and_missing_default_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    args = cli._parse(["snapshot", "--path", "/data"])
    merged = Arguments.from_cli(args, Config(quiet=True, compact=True))
    assert merged.command is Command.SNAPSHOT
    assert merged.app == str((tmp_path / "app.py").resolve())
    assert merged.url is None
    assert merged.quiet is True
    assert merged.compact is True

    with pytest.raises(ParseError, match="either --app or --url"):
        Arguments.from_cli(cli._parse(["pages", "--app", "a:app", "--url", "http://x"]), Config())

    with pytest.raises(ParseError, match="--url cannot be used with serve"):
        Arguments.from_cli(cli._parse(["serve", "--url", "http://x"]), Config())

    with pytest.raises(AppLoadError, match="cannot find"):
        load_app(merged.app)
