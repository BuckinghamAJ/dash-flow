"""Golden-file tests: the saved JSON in tests/snapshots/ is the record of
what good `dij` output looks like.

Regenerate after intentional changes with:
    DIJ_UPDATE_SNAPSHOTS=1 uv run pytest tests/test_cli.py
"""

import io
import os
from contextlib import redirect_stdout

import pytest

from dash_interaction_json import cli

APP = "examples.app:app"
SNAPDIR = os.path.join(os.path.dirname(__file__), "snapshots")


def run_dij(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


def assert_golden(name: str, text: str) -> None:
    path = os.path.join(SNAPDIR, name)
    if os.environ.get("DIJ_UPDATE_SNAPSHOTS"):
        with open(path, "w") as f:
            f.write(text)
    with open(path) as f:
        assert text == f.read(), f"output does not match {path}"


# -- pages ----------------------------------------------------------------


def test_pages_lists_every_registered_path() -> None:
    code, out = run_dij("pages", "--app", APP)
    assert code == 0
    assert_golden("pages.json", out)


# -- snapshot ---------------------------------------------------------------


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
    code, out = run_dij("snapshot", "--path", path, "--format", fmt, "--app", APP)
    assert code == 0
    assert_golden(golden, out)


def test_tree_is_the_default_format() -> None:
    code, explicit = run_dij("snapshot", "--path", "/data", "--format", "tree", "--app", APP)
    code, default = run_dij("snapshot", "--path", "/data", "--app", APP)
    assert code == 0
    assert default == explicit


# -- callbacks --------------------------------------------------------------


def test_callbacks_matches_golden() -> None:
    code, out = run_dij("callbacks", "--app", APP)
    assert code == 0
    assert_golden("callbacks.json", out)


# -- invoke -----------------------------------------------------------------


def test_invoke_with_explicit_value_matches_golden() -> None:
    code, out = run_dij(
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
    code, out = run_dij("invoke", "--output", "data-graph.figure", "--app", APP)
    assert code == 0
    # The dropdown starts on "growth"; the figure title must reflect that.
    assert '"title": "Revenue growth (%)"' in out


def test_invoke_parses_json_values() -> None:
    code, out = run_dij(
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
    code, _out = run_dij("invoke", "--output", "nope.children", "--app", APP)
    assert code == 1


def test_invoke_clientside_fails_cleanly() -> None:
    code, _out = run_dij("invoke", "--output", "_pages_dummy.children", "--app", APP)
    assert code == 1


# -- set ---------------------------------------------------------------------


def test_set_matches_golden() -> None:
    code, out = run_dij("set", "data-dropdown.value=margin", "--app", APP)
    assert code == 0
    assert_golden("set_dropdown_margin.json", out)


def test_set_reports_scalar_before_and_after() -> None:
    code, out = run_dij("set", "counter-btn.n_clicks=3", "--app", APP)
    assert code == 0
    assert '"from": 0' in out
    assert '"after": "Clicks: 3"' in out


def test_set_without_triggered_callback_fails_cleanly() -> None:
    code, _out = run_dij("set", "counter-output.children=hi", "--app", APP)
    assert code == 1


# -- explore -----------------------------------------------------------------


def test_explore_matches_golden() -> None:
    code, out = run_dij("explore", "data-dropdown.value", "--app", APP)
    assert code == 0
    assert_golden("explore_dropdown.json", out)


def test_explore_collects_every_option() -> None:
    code, out = run_dij("explore", "data-dropdown.value", "--app", APP)
    assert code == 0
    assert '"growth"' in out and '"margin"' in out


def test_explore_without_options_fails_cleanly() -> None:
    code, _out = run_dij("explore", "counter-btn.n_clicks", "--app", APP)
    assert code == 1


# -- errors -----------------------------------------------------------------


def test_missing_app_fails_cleanly(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    code, _out = run_dij("pages")
    assert code == 1
