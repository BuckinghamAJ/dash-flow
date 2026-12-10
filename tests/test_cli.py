"""Golden-file tests: the saved JSON in tests/snapshots/ is the record of
what good `dash-flow` output looks like.

Regenerate after intentional changes with:
    DASH_FLOW_UPDATE_SNAPSHOTS=1 uv run pytest tests/test_cli.py
"""

import io
import os
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from dash_flow import __version__, cli

APP = "examples.app:app"
SNAPDIR = Path(__file__).parent / "snapshots"


def run_cli(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


def assert_golden(name: str, text: str) -> None:
    path = SNAPDIR / name
    if os.environ.get("DASH_FLOW_UPDATE_SNAPSHOTS"):
        path.write_text(text)
    assert text == path.read_text(), f"output does not match {path}"


def test_pages_lists_every_registered_path() -> None:
    code, out = run_cli("pages", "--app", APP)
    assert code == 0
    assert_golden("pages.json", out)


@pytest.mark.parametrize(
    ("path", "fmt", "golden"),
    [
        ("/", "tree", "snapshot_home_tree.json"),
        ("/counter", "tree", "snapshot_counter_tree.json"),
        ("/counter", "flat", "snapshot_counter_flat.json"),
        ("/data", "tree", "snapshot_data_tree.json"),
        ("/data", "flat", "snapshot_data_flat.json"),
    ],
)
def test_snapshot_matches_golden(path: str, fmt: str, golden: str) -> None:
    code, out = run_cli("snapshot", "--path", path, "--format", fmt, "--app", APP)
    assert code == 0
    assert_golden(golden, out)


def test_tree_is_the_default_format() -> None:
    code, explicit = run_cli("snapshot", "--path", "/data", "--format", "tree", "--app", APP)
    code, default = run_cli("snapshot", "--path", "/data", "--app", APP)
    assert code == 0
    assert default == explicit


def test_callbacks_matches_golden() -> None:
    code, out = run_cli("callbacks", "--app", APP)
    assert code == 0
    assert_golden("callbacks.json", out)


def test_invoke_with_explicit_value_matches_golden() -> None:
    code, out = run_cli(
        "invoke",
        "--output",
        "counter-output.children",
        "--set",
        "counter-btn.n_clicks=3",
        "--app",
        APP,
    )
    assert code == 0
    assert_golden("invoke_counter_set3.json", out)


def test_invoke_uses_current_values_when_not_set() -> None:
    code, out = run_cli("invoke", "--output", "data-graph.figure", "--app", APP)
    assert code == 0
    # The dropdown starts on "growth"; the figure title must reflect that.
    assert '"title": "Revenue growth (%)"' in out


def test_invoke_parses_json_values() -> None:
    code, out = run_cli(
        "invoke",
        "--output",
        "counter-output.children",
        "--set",
        "counter-btn.n_clicks=5",
        "--app",
        APP,
    )
    assert code == 0
    assert '"Clicks: 5"' in out


def test_invoke_unknown_output_fails_cleanly() -> None:
    code, _out = run_cli("invoke", "--output", "nope.children", "--app", APP)
    assert code == 1


def test_invoke_clientside_fails_cleanly() -> None:
    code, _out = run_cli("invoke", "--output", "_pages_dummy.children", "--app", APP)
    assert code == 1


def test_set_matches_golden() -> None:
    code, out = run_cli("set", "data-dropdown.value=margin", "--app", APP)
    assert code == 0
    assert_golden("set_dropdown_margin.json", out)


def test_set_reports_scalar_before_and_after() -> None:
    code, out = run_cli("set", "counter-btn.n_clicks=3", "--app", APP)
    assert code == 0
    assert '"from": 0' in out
    assert '"after": "Clicks: 3"' in out


def test_set_without_triggered_callback_fails_cleanly() -> None:
    code, _out = run_cli("set", "counter-output.children=hi", "--app", APP)
    assert code == 1


def test_explore_matches_golden() -> None:
    code, out = run_cli("explore", "data-dropdown.value", "--app", APP)
    assert code == 0
    assert_golden("explore_dropdown.json", out)


def test_explore_collects_every_option() -> None:
    code, out = run_cli("explore", "data-dropdown.value", "--app", APP)
    assert code == 0
    assert '"growth"' in out
    assert '"margin"' in out


def test_explore_without_options_fails_cleanly() -> None:
    code, _out = run_cli("explore", "counter-btn.n_clicks", "--app", APP)
    assert code == 1


def test_missing_app_fails_cleanly(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    code, _out = run_cli("pages")
    assert code == 1


def test_version_flag_prints_package_version(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["--version"])
    assert exc_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"dash-flow {__version__}"
