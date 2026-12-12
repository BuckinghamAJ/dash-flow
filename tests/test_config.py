"""Tests for centralized configuration, env/pyproject precedence, and CLI flags."""

from __future__ import annotations

import json
from pathlib import Path

import dash
import pytest
from dash import Input, Output, dcc, html
from test_cli import APP, run_cli

from dash_flow import cli
from dash_flow.client import from_app
from dash_flow.config import DEFAULT_MAX_CASCADE_STEPS, Config
from dash_flow.engine import apply_change
from dash_flow.errors import CallbackCycleError, ConfigError
from dash_flow.testing import DashFlowFactory, expect


def test_config_defaults() -> None:
    cfg = Config.load()
    assert cfg.app is None
    assert cfg.url is None
    assert cfg.max_cascade_steps == DEFAULT_MAX_CASCADE_STEPS


def test_pyproject_and_env_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[tool.dash-flow]\napp = "toml.app:app"\nmax_cascade_steps = 12\n',
        encoding="utf-8",
    )
    nested = tmp_path / "sub" / "pkg"
    nested.mkdir(parents=True)

    from_toml = Config.load(cwd=nested)
    assert from_toml.app == "toml.app:app"
    assert from_toml.max_cascade_steps == 12

    monkeypatch.setenv("DASH_FLOW_APP", "env.app:app")
    monkeypatch.setenv("DASH_FLOW_MAX_CASCADE_STEPS", "75")
    from_env = Config.load(cwd=nested)
    assert from_env.app == "env.app:app"
    assert from_env.max_cascade_steps == 75


@pytest.mark.parametrize(
    ("env_var", "bad_value"),
    [
        ("DASH_FLOW_MAX_CASCADE_STEPS", "0"),
        ("DASH_FLOW_MAX_CASCADE_STEPS", "-1"),
        ("DASH_FLOW_MAX_CASCADE_STEPS", "abc"),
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

    monkeypatch.setenv("DASH_FLOW_MAX_CASCADE_STEPS", "2")
    with pytest.raises(CallbackCycleError, match="exceeded 2 steps"):
        apply_change(from_app(app), "n0.data=1")

    monkeypatch.setenv("DASH_FLOW_MAX_CASCADE_STEPS", "5")
    res = apply_change(from_app(app), "n0.data=1")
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

    dash_flow() | expect("greeting.children", "hello-cfg")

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

    monkeypatch.setenv("DASH_FLOW_APP", str(app_file_2))
    dash_flow() | expect("env-greeting.children", "from-env-app")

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


def test_quiet_flag_suppresses_notice_but_keeps_errors(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, _out = run_cli("-q", "pages", "--app", APP)
    assert code == 0
    assert capsys.readouterr().err == ""

    err_code, _out = run_cli("--quiet", "invoke", "--output", "missing.children", "--app", APP)
    assert err_code == 1
    assert "error:" in capsys.readouterr().err


def test_health_strict_treats_warnings_as_failures() -> None:
    code, out = run_cli("health", "--app", APP)
    assert code == 0
    assert json.loads(out)["ok"] is True

    strict_code, strict_out = run_cli("health", "--strict", "--app", APP)
    assert strict_code == 1
    assert json.loads(strict_out)["ok"] is False


def test_compact_flag_outputs_single_line_json() -> None:
    code, out = run_cli("--compact", "pages", "--app", APP)
    assert code == 0
    assert out == '["/","/counter","/data","/filters"]\n'


def test_serve_rejects_url_and_missing_default_app_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert cli.main(["serve", "--url", "http://x"]) == 1
    assert "--url" in capsys.readouterr().err

    assert cli.main(["pages"]) == 1
    assert "app.py" in capsys.readouterr().err
