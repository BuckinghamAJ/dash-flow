"""Health checks: the example app is healthy; a broken app fails with exit 1."""

import io
import json
from contextlib import redirect_stdout

from dash_flow import cli
from dash_flow.client import open_client
from dash_flow.inspect import has_failures, run_checks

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
    checks = run_checks(open_client(str(broken)))
    assert has_failures(checks)
    assert any("does-not-exist" in c.message for c in checks)


def test_example_app_is_healthy() -> None:
    checks = run_checks(open_client("examples.app:app"))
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


def test_multipage_shell_component_passes_health(tmp_path) -> None:
    import dash

    saved_registry = dict(dash.page_registry)
    dash.page_registry.clear()
    try:
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        (pages_dir / "home.py").write_text(
            """
import dash
from dash import Input, Output, html

dash.register_page(__name__, path="/")
layout = html.Div([html.Button("Go", id="go-btn", n_clicks=0)])


@dash.callback(Output("shell-store", "data"), Input("go-btn", "n_clicks"))
def write_shell(n):
    return {"clicks": n or 0}
"""
        )
        app_file = tmp_path / "shell_app.py"
        app_file.write_text(
            f"""
import dash
from dash import dcc, html

app = dash.Dash(
    __name__,
    use_pages=True,
    pages_folder={str(pages_dir)!r},
    suppress_callback_exceptions=True,
)
app.layout = html.Div([dcc.Store(id="shell-store", data={{}}), dash.page_container])
"""
        )
        checks = run_checks(open_client(str(app_file)))
        assert not has_failures(checks)
    finally:
        dash.page_registry.clear()
        dash.page_registry.update(saved_registry)
