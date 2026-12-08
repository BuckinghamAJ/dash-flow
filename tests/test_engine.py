"""Tests for core Dash state-simulation engine upgrades."""

from __future__ import annotations

import json
from pathlib import Path

import dash
import pytest
from dash import Input, Output, State, ctx, dcc, html, no_update
from dash.exceptions import PreventUpdate
from test_cli import run_dij

from dash_interaction_json import cli
from dash_interaction_json.errors import CallbackCycleError
from dash_interaction_json.invoke import apply_set, invoke, run_initial_callbacks
from dash_interaction_json.layout import NodeView, component_props, snapshot
from dash_interaction_json.load import from_app, load_app
from dash_interaction_json.state import SessionState, StatefulAppSession


def test_cascading_callbacks_and_triggered_id() -> None:
    app = dash.Dash("cascade")
    app.layout = html.Div(
        [
            dcc.Dropdown(id="step-a", options=["x", "y"], value="x"),
            dcc.Store(id="step-b", data="init-b"),
            html.Div("init-c", id="step-c"),
        ]
    )

    @app.callback(Output("step-b", "data"), Input("step-a", "value"))
    def a_to_b(val: str) -> str:
        return f"b:{val}"

    @app.callback(Output("step-c", "children"), Input("step-b", "data"))
    def b_to_c(val: str) -> str:
        return f"c:{val}|trig={ctx.triggered_id}"

    result = apply_set(from_app(app), "step-a.value=y")
    by_target = {f"{c.id}.{c.prop}": c for c in result.outputs}
    assert by_target["step-b.data"].after == "b:y"
    assert by_target["step-c.children"].after == "c:b:y|trig=step-b"


def test_cascading_cycle_raises_callback_cycle_error() -> None:
    app = dash.Dash("cycle")
    app.layout = html.Div(
        [
            dcc.Store(id="node-a", data=0),
            dcc.Store(id="node-b", data=0),
        ]
    )

    @app.callback(
        Output("node-b", "data", allow_duplicate=True),
        Input("node-a", "data"),
        prevent_initial_call=True,
    )
    def a_to_b(n: int) -> int:
        return n + 1

    @app.callback(
        Output("node-a", "data", allow_duplicate=True),
        Input("node-b", "data"),
        prevent_initial_call=True,
    )
    def b_to_a(n: int) -> int:
        return n + 1

    with pytest.raises(CallbackCycleError, match="exceeded"):
        apply_set(from_app(app), "node-a.data=1")


def test_prevent_update_204_stops_cascade_and_preserves_state() -> None:
    app = dash.Dash("prevent")
    app.layout = html.Div(
        [
            dcc.Input(id="inp", value="start"),
            dcc.Store(id="mid", data="keep-mid"),
            html.Div("keep-end", id="end"),
        ]
    )

    @app.callback(Output("mid", "data"), Input("inp", "value"))
    def first(val: str) -> str:
        if val == "block":
            raise PreventUpdate
        return f"mid:{val}"

    @app.callback(Output("end", "children"), Input("mid", "data"))
    def second(val: str) -> str:
        return f"end:{val}"

    sess = from_app(app)
    direct = invoke(sess, "mid.data", ())
    assert not direct.prevented

    blocked = apply_set(sess, "inp.value=block")
    assert blocked.outputs == ()


def test_no_update_omits_prop_while_explicit_none_updates() -> None:
    app = dash.Dash("no_update_test")
    app.layout = html.Div(
        [
            dcc.Input(id="mode", value="init"),
            html.Div("keep-1", id="out-1"),
            html.Div("keep-2", id="out-2"),
            html.Div("after-2", id="downstream"),
        ]
    )

    @app.callback(
        Output("out-1", "children"),
        Output("out-2", "children"),
        Input("mode", "value"),
    )
    def multi(mode: str) -> tuple[object, object]:
        if mode == "partial":
            return "updated-1", no_update
        if mode == "clear":
            return no_update, None
        return no_update, no_update

    @app.callback(
        Output("downstream", "children"),
        Input("out-2", "children"),
        prevent_initial_call=True,
    )
    def on_out2(val: object) -> str:
        return f"down:{val!r}"

    sess = from_app(app)

    partial = apply_set(sess, "mode.value=partial")
    assert [(c.id, c.after) for c in partial.outputs] == [("out-1", "updated-1")]

    cleared = apply_set(sess, "mode.value=clear")
    assert [(c.id, c.after) for c in cleared.outputs] == [
        ("out-2", None),
        ("downstream", "down:None"),
    ]

    all_skipped = apply_set(sess, "mode.value=noop")
    assert all_skipped.outputs == ()


def test_dynamic_children_overlay_and_subsequent_interaction() -> None:
    app = dash.Dash("dynamic", suppress_callback_exceptions=True)
    app.layout = html.Div(
        [
            html.Button("Open", id="open-btn", n_clicks=0),
            html.Div(id="modal-slot"),
        ]
    )

    @app.callback(
        Output("modal-slot", "children"),
        Input("open-btn", "n_clicks"),
        prevent_initial_call=True,
    )
    def mount_modal(n: int) -> object:
        if not n:
            return no_update
        return html.Div(
            [
                html.Button("Inner", id="dyn-btn", n_clicks=0),
                html.Div("inner:0", id="dyn-out"),
            ],
            id="modal-box",
        )

    @app.callback(
        Output("dyn-out", "children"),
        Input("dyn-btn", "n_clicks"),
        prevent_initial_call=True,
    )
    def click_inner(n: int) -> str:
        return f"inner:{n}"

    base = from_app(app)
    res1 = apply_set(base, "open-btn.n_clicks=1")
    state = SessionState().with_output("open-btn", "n_clicks", 1)
    for c in res1.outputs:
        state = state.with_output(c.id, c.prop, c.after)

    stateful = StatefulAppSession(client=base.client, app=base.app, state=state)
    snap = snapshot(stateful.page_layout("/"), stateful.dependencies())
    assert isinstance(snap, NodeView)
    props = component_props(stateful, path="/")
    assert "modal-box" in props
    assert "dyn-btn" in props
    assert props["dyn-out"]["children"] == "inner:0"

    res2 = apply_set(stateful, "dyn-btn.n_clicks=1", path="/")
    assert [(c.id, c.after) for c in res2.outputs] == [("dyn-out", "inner:1")]


def test_allow_duplicate_and_exact_find_callback() -> None:
    app = dash.Dash("dup_exact")
    app.layout = html.Div(
        [
            html.Button("A", id="btn-a", n_clicks=0),
            html.Button("B", id="btn-b", n_clicks=0),
            html.Div("init", id="out"),
            html.Div("init-extra", id="extra_out"),
        ]
    )

    @app.callback(Output("out", "children"), Input("btn-a", "n_clicks"), prevent_initial_call=True)
    def cb_a(n: int) -> str:
        return f"a:{n}"

    @app.callback(
        Output("out", "children", allow_duplicate=True),
        Input("btn-b", "n_clicks"),
        prevent_initial_call=True,
    )
    def cb_b(n: int) -> str:
        return f"b:{n}"

    @app.callback(
        Output("extra_out", "children"),
        Input("btn-a", "n_clicks"),
        prevent_initial_call=True,
    )
    def cb_extra(n: int) -> str:
        return f"extra:{n}"

    sess = from_app(app)
    exact = sess.find_callback("out.children")
    assert exact.output == "out.children"

    res_b = apply_set(sess, "btn-b.n_clicks=2")
    assert [(c.id, c.prop, c.after) for c in res_b.outputs] == [("out", "children", "b:2")]


def test_single_page_all_page_paths_isolated_from_page_registry() -> None:
    # Populate global dash.page_registry via the multi-page example app first.
    _ = load_app("examples.app:app")
    assert dash.page_registry

    single = dash.Dash("isolated_single")
    single.layout = html.Div(
        [html.Button("Go", id="s-btn", n_clicks=0), html.Div("hi", id="s-out")]
    )

    @single.callback(Output("s-out", "children"), Input("s-btn", "n_clicks"))
    def on_s(n: int) -> str:
        return f"s:{n}"

    sess = from_app(single)
    assert sess.pages() == []
    assert sess.all_page_paths() == ["/"]
    props = component_props(sess)
    assert "s-btn" in props
    assert props["s-out"]["children"] == "hi"


def test_initial_callbacks_respect_prevent_initial_call() -> None:
    app = dash.Dash("initial")
    app.layout = html.Div(
        [
            dcc.Input(id="seed", value="hello"),
            html.Div("eager-init", id="eager"),
            html.Div("lazy-init", id="lazy"),
            html.Div("cascaded-init", id="cascaded"),
        ]
    )

    @app.callback(Output("eager", "children"), Input("seed", "value"))
    def on_eager(val: str) -> str:
        return f"eager:{val}"

    @app.callback(Output("cascaded", "children"), Input("eager", "children"))
    def on_cascade(val: str) -> str:
        return f"cascaded:{val}"

    @app.callback(Output("lazy", "children"), Input("seed", "value"), prevent_initial_call=True)
    def on_lazy(val: str) -> str:
        return f"lazy:{val}"

    changes, blocked = run_initial_callbacks(from_app(app), path="/")
    assert blocked == ()
    by_id = {c.id: c.after for c in changes}
    assert by_id == {"eager": "eager:hello", "cascaded": "cascaded:eager:hello"}


def test_initial_callbacks_can_read_state_children() -> None:
    app = dash.Dash("state_children")
    app.layout = html.Div(
        [
            html.Div("seed-text", id="label-src"),
            html.Button("Copy", id="copy-btn", n_clicks=0),
            html.Div("", id="copy-dst"),
        ]
    )

    @app.callback(
        Output("copy-dst", "children"),
        Input("copy-btn", "n_clicks"),
        State("label-src", "children"),
        prevent_initial_call=True,
    )
    def copy(_n: int, text: str) -> str:
        return f"copied:{text}"

    res = apply_set(from_app(app), "copy-btn.n_clicks=1")
    assert [(c.id, c.after) for c in res.outputs] == [("copy-dst", "copied:seed-text")]


CASCADE_DAEMON_APP = """
import dash
from dash import Input, Output, html, no_update

app = dash.Dash("daemon_cascade", suppress_callback_exceptions=True)
app.layout = html.Div([
    html.Button("Mount", id="mount-btn", n_clicks=0),
    html.Div(id="slot"),
    html.Div("none", id="mirror"),
])

@app.callback(Output("slot", "children"), Input("mount-btn", "n_clicks"), prevent_initial_call=True)
def mount(n):
    if not n:
        return no_update
    return html.Div([html.Div(f"mounted:{n}", id="mounted-label")], id="mounted-box")

@app.callback(Output("mirror", "children"), Input("slot", "children"), prevent_initial_call=True)
def mirror(_children):
    return "mirrored"
"""


def test_daemon_inherits_cascading_and_dynamic_children(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    app_file = tmp_path / "app.py"
    app_file.write_text(CASCADE_DAEMON_APP)
    spec = str(app_file)
    assert cli.main(["serve", "--app", spec]) == 0
    try:
        code, set_out = run_dij("set", "mount-btn.n_clicks=1", "--app", spec)
        assert code == 0
        payload = json.loads(set_out)
        outputs = {item["id"]: item["after"] for item in payload["outputs"]}
        assert outputs["mirror"] == "mirrored"

        code, snap_out = run_dij("snapshot", "--path", "/", "--app", spec)
        assert code == 0
        assert "mounted-label" in snap_out
        assert "mounted:1" in snap_out
    finally:
        assert cli.main(["serve", "--stop", "--app", spec]) == 0
