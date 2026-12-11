"""Integration tests for Dash pattern-matching callbacks (`MATCH`, `ALL`, `ALLSMALLER`)."""

from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from pathlib import Path

import dash
import pytest
from dash import ALL, ALLSMALLER, MATCH, Input, Output, State, ctx, dcc, html, no_update

from dash_flow import cli
from dash_flow.errors import CallbackNotFoundError
from dash_flow.health import has_failures, run_checks
from dash_flow.invoke import InputSetting, apply_setting, invoke
from dash_flow.load import from_app, session
from dash_flow.pattern import WildcardKind, has_wildcard, wildcard_kind
from dash_flow.testing import (
    DashFlowFactory,
    click,
    expect,
    expect_absent,
    expect_changed,
    expect_present,
    expect_unchanged,
    goto,
    set_prop,
)


def _run_cli(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


def test_match_isolation_and_triggered_id(dash_flow: DashFlowFactory) -> None:
    app = dash.Dash("pm_match")
    app.layout = html.Div(
        [
            *[
                html.Div(
                    [
                        dcc.Dropdown(
                            id={"type": "filter", "index": idx},
                            options=["a", "b", "c"],
                            value="a",
                        ),
                        html.Div(id={"type": "out", "index": idx}),
                    ]
                )
                for idx in range(3)
            ],
            *[
                html.Div(
                    [
                        dcc.Input(id={"type": "cell", "group": group, "index": idx}, value="x"),
                        html.Div(id={"type": "cell-out", "group": group, "index": idx}),
                    ]
                )
                for group, idx in (("a", 0), ("a", 1), ("b", 0))
            ],
        ]
    )

    @app.callback(
        Output({"type": "out", "index": MATCH}, "children"),
        Input({"type": "filter", "index": MATCH}, "value"),
    )
    def update_row(value: str) -> str:
        trig = ctx.triggered_id
        return f"val={value}|trig={trig['index'] if isinstance(trig, dict) else trig}"

    @app.callback(
        Output({"type": "cell-out", "group": MATCH, "index": MATCH}, "children"),
        Input({"type": "cell", "group": MATCH, "index": MATCH}, "value"),
    )
    def update_cell(value: str) -> str:
        trig = ctx.triggered_id
        return f"{trig['group']}-{trig['index']}:{value}" if isinstance(trig, dict) else value

    step1 = (
        dash_flow(app)
        | expect('{"type":"out","index":0}.children', "val=a|trig=None")
        | expect('{"type":"out","index":1}.children', "val=a|trig=None")
        | set_prop('{"type":"filter","index":1}.value', "b")
        | expect_changed('{"type":"out","index":1}.children', "val=b|trig=1")
        | expect_unchanged('{"type":"out","index":0}.children')
        | expect_unchanged('{"type":"out","index":2}.children')
    )

    (
        step1
        | set_prop('{"type":"cell","group":"a","index":1}.value', "y")
        | expect_changed('{"type":"cell-out","group":"a","index":1}.children', "a-1:y")
        | expect_unchanged('{"type":"cell-out","group":"a","index":0}.children')
        | expect_unchanged('{"type":"cell-out","group":"b","index":0}.children')
    )


def test_all_input_aggregation_and_state_id(dash_flow: DashFlowFactory) -> None:
    app = dash.Dash("pm_all_input")
    app.layout = html.Div(
        [
            dcc.Dropdown(id={"type": "filter", "index": 0}, options=["a", "b"], value="a"),
            dcc.Dropdown(id={"type": "filter", "index": 1}, options=["a", "b"], value="b"),
            dcc.Dropdown(id={"type": "filter", "index": 2}, options=["a", "b"], value="a"),
            html.Div(id="summary"),
        ]
    )

    @app.callback(
        Output("summary", "children"),
        Input({"type": "filter", "index": ALL}, "value"),
        State({"type": "filter", "index": ALL}, "id"),
    )
    def summarize(values: list[str], ids: list[dict[str, object]]) -> str:
        pairs = [f"{cid['index']}={val}" for cid, val in zip(ids, values, strict=True)]
        trig = ctx.triggered_id
        trig_idx = trig["index"] if isinstance(trig, dict) else None
        return f"{','.join(pairs)}|trig={trig_idx}"

    (
        dash_flow(app)
        | expect("summary.children", "0=a,1=b,2=a|trig=None")
        | set_prop('{"type":"filter","index":2}.value', "b")
        | expect_changed("summary.children", "0=a,1=b,2=b|trig=2")
    )


def test_allsmaller_cumulative_and_empty_boundary(dash_flow: DashFlowFactory) -> None:
    app = dash.Dash("pm_allsmaller")
    app.layout = html.Div(
        [dcc.Input(id={"type": "filter", "index": idx}, value=f"v{idx}") for idx in range(3)]
        + [html.Div(id={"type": "cum", "index": idx}) for idx in range(3)]
        + [html.Div("init", id={"type": "upstream", "index": idx}) for idx in range(3)]
    )

    @app.callback(
        Output({"type": "cum", "index": MATCH}, "children"),
        Input({"type": "filter", "index": MATCH}, "value"),
        State({"type": "filter", "index": ALLSMALLER}, "value"),
    )
    def cum_state(val: str, prev_vals: list[str]) -> str:
        return f"{val}|prev={','.join(prev_vals)}"

    @app.callback(
        Output({"type": "upstream", "index": MATCH}, "children"),
        Input({"type": "filter", "index": ALLSMALLER}, "value"),
        prevent_initial_call=True,
    )
    def upstream_changed(prev_vals: list[str]) -> str:
        return f"up={','.join(prev_vals)}"

    (
        dash_flow(app)
        | expect('{"type":"cum","index":0}.children', "v0|prev=")
        | expect('{"type":"cum","index":1}.children', "v1|prev=v0")
        | expect('{"type":"cum","index":2}.children', "v2|prev=v0,v1")
        | set_prop('{"type":"filter","index":0}.value', "z0")
        | expect_unchanged('{"type":"upstream","index":0}.children')
        | expect_changed('{"type":"upstream","index":1}.children', "up=z0")
        | expect_changed('{"type":"upstream","index":2}.children', "up=z0,v1")
    )


def test_all_output_and_mixed_multi_output(dash_flow: DashFlowFactory) -> None:
    app = dash.Dash("pm_all_output")
    app.layout = html.Div(
        [
            html.Button("Apply", id="apply-btn", n_clicks=0),
            html.Div(id={"type": "out", "index": 0}),
            html.Div(id={"type": "out", "index": 1}),
            html.Div(id="summary"),
        ]
    )

    @app.callback(
        Output({"type": "out", "index": ALL}, "title"),
        Output("summary", "children"),
        Input("apply-btn", "n_clicks"),
        State({"type": "out", "index": ALL}, "id"),
    )
    def apply_titles(clicks: int, ids: list[dict[str, object]]) -> tuple[list[str], str]:
        titles = [f"item-{cid['index']}-{clicks}" for cid in ids]
        return titles, f"count={len(ids)}|clicks={clicks}"

    (
        dash_flow(app)
        | expect('{"type":"out","index":0}.title', "item-0-0")
        | expect('{"type":"out","index":1}.title', "item-1-0")
        | expect("summary.children", "count=2|clicks=0")
        | click("apply-btn")
        | expect_changed('{"type":"out","index":0}.title', "item-0-1")
        | expect_changed('{"type":"out","index":1}.title', "item-1-1")
        | expect_changed("summary.children", "count=2|clicks=1")
    )


def test_plain_input_to_match_fanout_and_allow_duplicate(dash_flow: DashFlowFactory) -> None:
    app = dash.Dash("pm_fanout_dup")
    app.layout = html.Div(
        [
            html.Button("Style All", id="style-all-btn", n_clicks=0),
            html.Button("Row 0", id={"type": "row-btn", "index": 0}, n_clicks=0),
            html.Button("Row 1", id={"type": "row-btn", "index": 1}, n_clicks=0),
            html.Div(id={"type": "out", "index": 0}),
            html.Div(id={"type": "out", "index": 1}),
        ]
    )

    @app.callback(
        Output({"type": "out", "index": MATCH}, "className"),
        Input("style-all-btn", "n_clicks"),
        State({"type": "out", "index": MATCH}, "id"),
    )
    def style_all(clicks: int, cid: dict[str, object]) -> str:
        return f"all-{cid['index']}-{clicks}"

    @app.callback(
        Output({"type": "out", "index": MATCH}, "className", allow_duplicate=True),
        Input({"type": "row-btn", "index": MATCH}, "n_clicks"),
        prevent_initial_call=True,
    )
    def override_row(clicks: int) -> str:
        return f"row-{clicks}"

    (
        dash_flow(app)
        | expect('{"type":"out","index":0}.className', "all-0-0")
        | expect('{"type":"out","index":1}.className', "all-1-0")
        | click("style-all-btn")
        | expect_changed('{"type":"out","index":0}.className', "all-0-1")
        | expect_changed('{"type":"out","index":1}.className', "all-1-1")
        | click({"type": "row-btn", "index": 0})
        | expect_changed('{"type":"out","index":0}.className', "row-1")
        | expect_unchanged('{"type":"out","index":1}.className')
    )


def test_dynamic_mount_unmount_and_empty_all(dash_flow: DashFlowFactory) -> None:
    app = dash.Dash("pm_dynamic_mount", suppress_callback_exceptions=True)

    def make_row(idx: int, value: str) -> html.Div:
        return html.Div(
            [
                dcc.Input(id={"type": "filter", "index": idx}, value=value),
                html.Div(id={"type": "out", "index": idx}),
            ],
            id={"type": "row", "index": idx},
        )

    app.layout = html.Div(
        [
            html.Button("Add", id="add-btn", n_clicks=0),
            html.Button("Remove", id="remove-btn", n_clicks=0),
            html.Button("Clear", id="clear-btn", n_clicks=0),
            html.Button("Ping", id="ping-btn", n_clicks=0),
            html.Div([make_row(0, "a"), make_row(1, "b")], id="rows"),
            html.Div(id="summary"),
        ]
    )

    @app.callback(
        Output("rows", "children"),
        Input("add-btn", "n_clicks"),
        Input("remove-btn", "n_clicks"),
        Input("clear-btn", "n_clicks"),
        State("rows", "children"),
        prevent_initial_call=True,
    )
    def update_rows(
        _add: int,
        _remove: int,
        _clear: int,
        children: list[object] | None,
    ) -> list[object] | object:
        rows = list(children) if isinstance(children, list) else []
        if ctx.triggered_id == "clear-btn":
            return []
        if ctx.triggered_id == "remove-btn":
            return rows[:-1] if rows else no_update
        next_idx = len(rows)
        rows.append(make_row(next_idx, f"v{next_idx}"))
        return rows

    @app.callback(
        Output({"type": "out", "index": MATCH}, "children"),
        Input({"type": "filter", "index": MATCH}, "value"),
    )
    def row_label(value: str) -> str:
        return f"row:{value}"

    @app.callback(
        Output("summary", "children"),
        Input({"type": "filter", "index": ALL}, "value"),
    )
    def summary(values: list[str]) -> str:
        return f"count={len(values)}:{','.join(values)}"

    @app.callback(
        Output({"type": "out", "index": ALL}, "title"),
        Input("ping-btn", "n_clicks"),
        State({"type": "out", "index": ALL}, "id"),
        prevent_initial_call=True,
    )
    def ping(clicks: int, ids: list[dict[str, object]]) -> list[str]:
        return [f"ping-{clicks}-{cid['index']}" for cid in ids]

    added = (
        dash_flow(app)
        | expect("summary.children", "count=2:a,b")
        | click("add-btn")
        | expect_present({"type": "filter", "index": 2})
        | expect('{"type":"out","index":2}.children', "row:v2")
        | expect("summary.children", "count=3:a,b,v2")
    )

    removed = (
        added
        | click("remove-btn")
        | expect_absent({"type": "filter", "index": 2})
        | expect("summary.children", "count=2:a,b")
    )

    (
        removed
        | click("clear-btn")
        | expect_absent({"type": "filter", "index": 0})
        | expect("summary.children", "count=0:")
        | click("ping-btn")
        | expect_unchanged("summary.children")
    )


def test_exact_dict_id_dots_nested_paths_and_key_normalization(
    dash_flow: DashFlowFactory,
) -> None:
    app = dash.Dash("pm_exact_dict")
    item_id = {"type": "item", "key": "v1.2"}
    chart_id = {"type": "chart", "index": 0}
    btn_id = {"type": "go", "index": 0}
    app.layout = html.Div(
        [
            dcc.Input(id=item_id, value="alpha"),
            html.Button("Go", id=btn_id, n_clicks=0),
            dcc.Graph(id=chart_id, figure={"data": [], "layout": {"title": "Init"}}),
        ]
    )

    @app.callback(
        Output(chart_id, "figure"),
        Input(item_id, "value"),
        Input(btn_id, "n_clicks"),
    )
    def update_chart(item_val: str, clicks: int) -> dict[str, object]:
        return {"data": [{"name": item_val}], "layout": {"title": f"{item_val}:{clicks}"}}

    (
        dash_flow(app)
        | expect_present(item_id)
        | expect_absent({"type": "missing", "index": 99})
        | expect('{"index":0,"type":"chart"}.figure.layout.title', "alpha:0")
        | set_prop('{"type": "item", "key": "v1.2"}.value', "beta")
        | expect_changed('{"type": "chart", "index": 0}.figure')
        | expect('{"type": "chart", "index": 0}.figure.layout.title', "beta:0")
        | click(btn_id)
        | expect('{"index":0,"type":"chart"}.figure.layout.title', "beta:1")
        | expect('{"index":0,"type":"chart"}.figure.data.0.name', "beta")
    )


def test_cli_snapshot_health_callbacks_and_explore(tmp_path: Path) -> None:
    app_file = tmp_path / "pm_cli_app.py"
    app_file.write_text(
        """
import dash
from dash import ALL, MATCH, Input, Output, clientside_callback, dcc, html

app = dash.Dash("pm_cli")
app.layout = html.Div(
    [
        dcc.Dropdown(id={"type": "filter", "index": 0}, options=["north", "south"], value="north"),
        dcc.Dropdown(id={"type": "filter", "index": 1}, options=["north", "south"], value="south"),
        html.Div(id={"type": "out", "index": 0}),
        html.Div(id={"type": "out", "index": 1}),
        html.Div(id="summary"),
        html.Div(id={"type": "cs-out", "index": 0}),
    ]
)

@app.callback(
    Output({"type": "out", "index": MATCH}, "children"),
    Input({"type": "filter", "index": MATCH}, "value"),
)
def update_row(val):
    return f"row={val}"

@app.callback(
    Output("summary", "children"),
    Input({"type": "filter", "index": ALL}, "value"),
)
def update_summary(vals):
    return f"all={','.join(vals)}"

clientside_callback(
    "function(v) { return v; }",
    Output({"type": "cs-out", "index": MATCH}, "children"),
    Input({"type": "filter", "index": MATCH}, "value"),
)
"""
    )
    spec = str(app_file)

    code, snap_out = _run_cli("snapshot", "--format", "flat", "--app", spec)
    assert code == 0
    rows = {row["id"]: row for row in json.loads(snap_out)}
    filter0 = rows['{"index":0,"type":"filter"}']
    assert "input" in filter0["role"]
    assert "out" in json.dumps(filter0["callbacks"])

    code, set_out = _run_cli("set", '{"type": "filter", "index": 1}.value=north', "--app", spec)
    assert code == 0
    set_payload = json.loads(set_out)
    outputs = {item["id"]: item["after"] for item in set_payload["outputs"]}
    assert outputs['{"index":1,"type":"out"}'] == "row=north"
    assert outputs["summary"] == "all=north,north"
    assert len(set_payload["not_run"]) == 1
    assert "cs-out" in set_payload["not_run"][0]

    code, explore_out = _run_cli("explore", '{"index":0,"type":"filter"}.value', "--app", spec)
    assert code == 0
    explore_items = json.loads(explore_out)
    assert [item["set"]['{"index":0,"type":"filter"}.value'] for item in explore_items] == [
        "north",
        "south",
    ]

    code, cb_out = _run_cli("callbacks", "--app", spec)
    assert code == 0
    callbacks = {item["output"]: item for item in json.loads(cb_out)}
    assert "notes" not in callbacks["summary.children"]
    assert "notes" not in callbacks['{"index":["MATCH"],"type":"out"}.children']
    assert callbacks['{"index":["MATCH"],"type":"cs-out"}.children']["clientside"] is True

    code, health_out = _run_cli("health", "--app", spec)
    assert code == 0
    health_payload = json.loads(health_out)
    assert health_payload["ok"] is True

    saved_registry = dict(dash.page_registry)
    dash.page_registry.clear()
    try:
        pages_dir = tmp_path / "dup_pages"
        pages_dir.mkdir()
        (pages_dir / "home.py").write_text(
            """
import dash
from dash import html

dash.register_page(__name__, path="/")
layout = html.Div(
    [
        html.Div(id={"type": "dup", "index": 0}),
        html.Div(id={"index": 0, "type": "dup"}),
    ]
)
"""
        )
        dup_file = tmp_path / "pm_dup_app.py"
        dup_file.write_text(
            f"""
import dash

app = dash.Dash(__name__, use_pages=True, pages_folder={str(pages_dir)!r})
app.layout = dash.html.Div([dash.page_container])
"""
        )
        dup_checks = run_checks(session(str(dup_file)))
        assert has_failures(dup_checks)
        assert any('{"index":0,"type":"dup"}' in c.message for c in dup_checks)
    finally:
        dash.page_registry.clear()
        dash.page_registry.update(saved_registry)


def test_examples_app_filters_page_end_to_end(dash_flow: DashFlowFactory) -> None:
    step1 = (
        dash_flow("examples.app:app")
        | goto("/filters")
        | expect('{"index":0,"type":"filter-label"}.children', "Region: north")
        | expect('{"index":1,"type":"filter-history"}.children', "prior: north")
        | expect("filter-summary.children", "Active (2): 0=north, 1=south")
        | set_prop('{"type": "filter-select", "index": 0}.value', "east")
        | expect_changed('{"index":0,"type":"filter-label"}.children', "Region: east")
        | expect_changed("filter-summary.children", "Active (2): 0=east, 1=south")
    )

    step2 = (
        step1
        | click("add-filter-btn")
        | expect_present({"type": "filter-select", "index": 2})
        | expect('{"index":2,"type":"filter-label"}.children', "Region: east")
        | expect('{"index":2,"type":"filter-history"}.children', "prior: east, south")
        | expect("filter-summary.children", "Active (3): 0=east, 1=south, 2=east")
    )

    (
        step2
        | click("remove-filter-btn")
        | expect_absent({"type": "filter-select", "index": 2})
        | expect("filter-summary.children", "Active (2): 0=east, 1=south")
    )

    code, snap_out = _run_cli("snapshot", "--path", "/filters", "--app", "examples.app:app")
    assert code == 0
    assert "filter-select" in snap_out

    code, set_out = _run_cli(
        "set", '{"type":"filter-select","index":1}.value=west', "--app", "examples.app:app"
    )
    assert code == 0
    assert "0=north, 1=west" in set_out

    code, explore_out = _run_cli(
        "explore", '{"index":0,"type":"filter-select"}.value', "--app", "examples.app:app"
    )
    assert code == 0
    assert len(json.loads(explore_out)) == 4


def test_match_fanout_over_max_cascade_steps(dash_flow: DashFlowFactory) -> None:
    app = dash.Dash("pm_fanout_60")
    row_count = 60
    app.layout = html.Div(
        [
            html.Button("Go", id="go-btn", n_clicks=0),
            *[html.Div(id={"type": "row-out", "index": idx}) for idx in range(row_count)],
        ]
    )

    @app.callback(
        Output({"type": "row-out", "index": MATCH}, "children"),
        Input("go-btn", "n_clicks"),
        State({"type": "row-out", "index": MATCH}, "id"),
        prevent_initial_call=True,
    )
    def update_row(clicks: int, cid: dict[str, object]) -> str:
        return f"row-{cid['index']}-{clicks}"

    (
        dash_flow(app)
        | click("go-btn")
        | expect('{"index":0,"type":"row-out"}.children', "row-0-1")
        | expect('{"index":59,"type":"row-out"}.children', "row-59-1")
    )


def test_direct_invoke_ambiguous_match_settings_raises() -> None:
    app = dash.Dash("pm_ambiguous_invoke")
    app.layout = html.Div(
        [
            dcc.Input(id={"type": "filter", "index": 0}, value="a"),
            dcc.Input(id={"type": "filter", "index": 1}, value="b"),
            html.Div(id={"type": "out", "index": 0}),
            html.Div(id={"type": "out", "index": 1}),
        ]
    )

    @app.callback(
        Output({"type": "out", "index": MATCH}, "children"),
        Input({"type": "filter", "index": MATCH}, "value"),
    )
    def update_row(value: str) -> str:
        return f"val:{value}"

    sess = from_app(app)
    with pytest.raises(CallbackNotFoundError, match="ambiguous"):
        invoke(
            sess,
            '{"index":["MATCH"],"type":"out"}.children',
            settings=(
                InputSetting('{"index":0,"type":"filter"}', "value", "A"),
                InputSetting('{"index":1,"type":"filter"}', "value", "B"),
            ),
        )

    res = apply_setting(sess, InputSetting('{"type": "filter", "index": 0}', "value", "A"))
    assert [(c.id, c.after) for c in res.outputs] == [('{"index":0,"type":"out"}', "val:A")]


def test_initial_load_mixed_all_and_plain_output_with_zero_all_matches(
    dash_flow: DashFlowFactory,
) -> None:
    app = dash.Dash("pm_mixed_empty_all")
    app.layout = html.Div(
        [
            dcc.Input(id="seed", value="init"),
            html.Div("placeholder", id="other"),
        ]
    )

    @app.callback(
        Output({"type": "out", "index": ALL}, "title"),
        Output("other", "children"),
        Input("seed", "value"),
    )
    def sync_all(seed: str) -> tuple[list[str], str]:
        return [], f"other={seed}"

    (
        dash_flow(app)
        | expect("other.children", "other=init")
        | set_prop("seed.value", "next")
        | expect_changed("other.children", "other=next")
    )


def test_wildcard_kind_none_and_non_wildcard_none_token() -> None:
    assert wildcard_kind(["MATCH"]) is WildcardKind.MATCH
    assert wildcard_kind(["ALL"]) is WildcardKind.ALL
    assert wildcard_kind(["ALLSMALLER"]) is WildcardKind.ALLSMALLER
    assert wildcard_kind(["NONE"]) is WildcardKind.NONE
    assert wildcard_kind("plain") is WildcardKind.NONE
    assert not has_wildcard({"type": "x", "mode": ["NONE"]})


def test_input_setting_canonicalizes_id_and_concrete_dict_index_lookup() -> None:
    setting = InputSetting('{"type": "btn", "index": 0}', "n_clicks", 1)
    assert setting.id == '{"index":0,"type":"btn"}'

    app = dash.Dash("pm_concrete_dict_index")
    app.layout = html.Div(
        [
            html.Button("Go", id={"type": "btn", "index": 0}, n_clicks=0),
            html.Div("idle", id="out"),
        ]
    )

    @app.callback(
        Output("out", "children"),
        Input({"type": "btn", "index": 0}, "n_clicks"),
        prevent_initial_call=True,
    )
    def on_click(clicks: int) -> str:
        return f"clicks:{clicks}"

    sess = from_app(app)
    index = sess.callback_index()
    assert sess.callback_index() is index
    assert ('{"index":0,"type":"btn"}', "n_clicks") in index.trigger_index
    assert not index.wildcard_by_prop

    result = apply_setting(sess, setting)
    assert [(c.id, c.after) for c in result.outputs] == [("out", "clicks:1")]
