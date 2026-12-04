"""Health checks: the example app is healthy; a broken app fails with exit 1."""

import io
import json
from contextlib import redirect_stdout

from dash_interaction_json import cli
from dash_interaction_json.health import has_failures, run_checks
from dash_interaction_json.load import session

BROKEN_APP = """
import dash
from dash import Input, Output, html

app = dash.Dash("broken")
app.layout = html.Div([html.Div(id="x")])


@app.callback(Output("does-not-exist", "children"), Input("x", "value"))
def update(value):
    return value
"""


def test_broken_app_fails(tmp_path) -> None:
    broken = tmp_path / "broken.py"
    broken.write_text(BROKEN_APP)
    checks = run_checks(session(str(broken)))
    assert has_failures(checks)
    assert any("does-not-exist" in c.message for c in checks)


def test_example_app_is_healthy() -> None:
    checks = run_checks(session("examples.app:app"))
    assert not has_failures(checks)


def test_health_cli_exit_codes() -> None:
    out = io.StringIO()
    with redirect_stdout(out):
        good = cli.main(["health", "--app", "examples.app:app"])
    assert good == 0
    assert json.loads(out.getvalue())["ok"] is True


def test_health_cli_json_shape(tmp_path) -> None:
    broken = tmp_path / "broken.py"
    broken.write_text(BROKEN_APP)
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(["health", "--app", str(broken)])
    assert code == 1
    result = json.loads(out.getvalue())
    assert result["ok"] is False
    assert any(
        check["status"] == "fail" and "does-not-exist" in check["message"]
        for check in result["checks"]
    )
