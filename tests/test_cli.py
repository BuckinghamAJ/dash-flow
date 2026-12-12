"""High-level CLI contract tests against `examples.app:app`."""

from __future__ import annotations

import io
import json
from contextlib import redirect_stdout

import pytest

from dash_flow import __version__, cli
from dash_flow.parse import ComponentIdLike, JsonObj, JsonValue

APP = "examples.app:app"


def run_cli(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


def find_node_by_id(tree: JsonValue, component_id: ComponentIdLike) -> JsonObj | None:
    """Recursively locate a component node dict by its `id` in snapshot JSON."""
    if isinstance(tree, dict):
        if tree.get("id") == component_id:
            return tree
        children = tree.get("children")
        if children is not None:
            return find_node_by_id(children, component_id)
    elif isinstance(tree, list):
        for item in tree:
            hit = find_node_by_id(item, component_id)
            if hit is not None:
                return hit
    return None


def test_pages_lists_every_registered_path() -> None:
    code, out = run_cli("pages", "--app", APP)
    assert code == 0
    assert json.loads(out) == ["/", "/counter", "/data", "/filters"]


def test_snapshot_tree_contracts_across_pages() -> None:
    code_home, out_home = run_cli("snapshot", "--path", "/", "--app", APP)
    assert code_home == 0
    home = json.loads(out_home)
    assert home["type"] == "Div"
    assert "Welcome" in out_home

    code_counter, out_counter = run_cli("snapshot", "--path", "/counter", "--app", APP)
    assert code_counter == 0
    counter = json.loads(out_counter)
    btn = find_node_by_id(counter, "counter-btn")
    output = find_node_by_id(counter, "counter-output")
    assert btn is not None
    assert btn["n_clicks"] == 0
    assert btn["triggers"] == [{"on": "n_clicks", "updates": ["counter-output.children"]}]
    assert output is not None
    assert output["text"] == "Clicks: 0"
    assert output["updated_by"] == [{"prop": "children", "from": ["counter-btn.n_clicks"]}]

    code_data, out_data = run_cli("snapshot", "--path", "/data", "--app", APP)
    assert code_data == 0
    data = json.loads(out_data)
    dropdown = find_node_by_id(data, "data-dropdown")
    graph = find_node_by_id(data, "data-graph")
    assert dropdown is not None
    assert dropdown["options"] == ["growth", "margin"]
    assert dropdown["value"] == "growth"
    assert dropdown["triggers"] == [{"on": "value", "updates": ["data-graph.figure"]}]
    assert graph is not None
    assert graph["updated_by"] == [{"prop": "figure", "from": ["data-dropdown.value"]}]


def test_callbacks_returns_sorted_graph_with_options_and_notes() -> None:
    code, out = run_cli("callbacks", "--app", APP)
    assert code == 0
    items = json.loads(out)
    outputs = [item["output"] for item in items]
    assert outputs == sorted(outputs)
    by_output = {item["output"]: item for item in items}
    assert by_output["data-graph.figure"]["input_values"] == {
        "data-dropdown.value": ["growth", "margin"]
    }
    assert by_output["data-graph.figure"]["clientside"] is False
    assert by_output["_pages_dummy.children"]["clientside"] is True
    assert "notes" in by_output["_pages_dummy.children"]


def test_invoke_with_explicit_value_and_defaults() -> None:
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
    assert json.loads(out) == {"counter-output": {"children": "Clicks: 3"}}

    code_default, out_default = run_cli("invoke", "--output", "data-graph.figure", "--app", APP)
    assert code_default == 0
    fig = json.loads(out_default)["data-graph"]["figure"]
    assert fig["layout"]["title"] == "Revenue growth (%)"


def test_invoke_unknown_output_and_clientside_fail_cleanly() -> None:
    assert run_cli("invoke", "--output", "nope.children", "--app", APP)[0] == 1
    assert run_cli("invoke", "--output", "_pages_dummy.children", "--app", APP)[0] == 1


def test_set_reports_before_after_and_skipped_client_callbacks() -> None:
    code, out = run_cli("set", "data-dropdown.value=margin", "--app", APP)
    assert code == 0
    payload = json.loads(out)
    assert payload["changed"] == {"data-dropdown.value": {"from": "growth", "to": "margin"}}
    assert payload["skipped_client_callbacks"] == []
    assert len(payload["outputs"]) == 1
    output = payload["outputs"][0]
    assert output["id"] == "data-graph"
    assert output["changed"] is True
    assert output["after"]["layout"]["title"] == "Profit margin (%)"

    code_cnt, out_cnt = run_cli("set", "counter-btn.n_clicks=3", "--app", APP)
    assert code_cnt == 0
    cnt_payload = json.loads(out_cnt)
    assert cnt_payload["changed"] == {"counter-btn.n_clicks": {"from": 0, "to": 3}}
    assert cnt_payload["outputs"][0]["after"] == "Clicks: 3"


def test_set_without_triggered_callback_fails_cleanly() -> None:
    code, _out = run_cli("set", "counter-output.children=hi", "--app", APP)
    assert code == 1


def test_explore_collects_every_option() -> None:
    code, out = run_cli("explore", "data-dropdown.value", "--app", APP)
    assert code == 0
    items = json.loads(out)
    assert [item["set"] for item in items] == [
        {"data-dropdown.value": "growth"},
        {"data-dropdown.value": "margin"},
    ]
    assert all("skipped_client_callbacks" in item for item in items)
    titles = [
        item["outputs"]["data-graph.figure"]["data-graph"]["figure"]["layout"]["title"]
        for item in items
    ]
    assert titles == ["Revenue growth (%)", "Profit margin (%)"]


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
