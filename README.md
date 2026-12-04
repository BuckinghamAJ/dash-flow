# dash-interaction-json

Let an AI agent see a Dash app without a browser. `dij` loads your app in-process
(no server, no Playwright, milliseconds per command) and answers in plain JSON:
which pages exist, what is on the screen, which callbacks are wired to what, what
a callback returns, and whether the app is put together correctly.

## Install

```sh
uv add dash-interaction-json   # or: uv sync in this repo
```

## Commands

```sh
dij pages                                   # where can I go?
dij snapshot --path /data                   # what is on this page? (tree format)
dij snapshot --path /data --format flat     # one row per component
dij snapshot --path /data --frontend        # include style/class props for frontend work
dij callbacks                               # when I change X, what updates?
dij invoke --output data-graph.figure --set data-dropdown.value=margin
dij set data-dropdown.value=margin          # change it and show what changed
dij explore data-dropdown.value             # try every option, collect outputs
dij health                                  # is the app put together correctly?
```

By default `dij` opens `app.py` in the current folder and uses the variable called
`app` — the usual way a Dash app is started. If the app is somewhere else, pass
`--app examples.app:app` ("open `examples/app.py`, take the variable called `app`").

In this repo the example app lives in `examples/`, so commands look like:

```sh
uv run dij snapshot --path /data --app examples.app:app
```

**Attach mode** — instead of importing the app, point `--url` (or `DIJ_URL`) at a
Dash server that is already running and `dij` talks to it over HTTP. Useful when
the app is slow to import, or when an agent is driving a server someone else
started:

```sh
python app.py &                          # a normal, running Dash server
dij snapshot --path /counter --url http://localhost:8050
export DIJ_URL=http://localhost:8050     # then omit the flag everywhere
dij explore data-dropdown.value
dij set data-dropdown.value=margin
```

Page paths are discovered by following `href` links in the layouts, so
`snapshot`, `callbacks`, `invoke`, `set`, and `explore` work in attach mode.
`pages` and `health` need the page registry, which a running server does not
expose — use `--app` for those.

**Serve mode (the daemon)** — `dij serve` imports the app once and keeps it
warm in a background daemon, together with a *session*: the client-side value
model a browser tab would hold. Every later `dij` command for that app
auto-attaches (no flags); without a daemon, `dij` prints a one-line notice and
runs in-process as before.

```sh
dij serve --app examples.app:app         # start the daemon (idempotent)
dij set counter-btn.n_clicks=1           # remembered in the session...
dij snapshot --path /counter             # ...so the UI now shows "Clicks: 1"
dij invoke --output counter-output.children   # uses remembered input values
dij session                              # what the session remembers
# {"counter-btn.n_clicks": 1, "counter-output.children": "Clicks: 1"}
dij session reset                        # back to the layout's values
dij serve --status                       # pid, port, since, fingerprint
dij serve --stop
```

Why this matters for agents: `dij` can now test **multi-step interactions**.
Clicking a button accumulates (`n_clicks=1`, then `2`), a `set` sticks for later
commands, and `snapshot` shows what the app would really render after those
steps — which in-process one-shot runs (or Dash's stateless server) cannot do.
`set` records its input and the outputs it caused; `invoke --set` records only
the explicit values; `explore` records nothing.

The daemon also watches the app's source files. Before every command it
re-checks a fingerprint of the source; when it changed, the daemon reloads the
app in place, resets the session, and says so on stderr:
`dij: app source changed; daemon reloaded and reset the session`. A stale
answer is never returned, and you never restart the daemon by hand after
touching code.

State lives in `$XDG_RUNTIME_DIR/dij/` (one small JSON file per app spec); two
apps can be served at once. If the daemon dies, the next command falls back to
in-process automatically. `dij serve` is the one command that never attaches to
its own daemon.

## What the output means

**pages** — a JSON list of paths: `["/", "/counter", "/data"]`.

**snapshot (tree, the default)** — the page as nested JSON. Noise (styles, class
names, namespaces) is removed. Each component shows its `type`, its `id` if it has
one, its simple props (`value`, `options`, …), and its wiring:

- `triggers`: props of this component that start callbacks, and what they
  update (`{"on": "n_clicks", "updates": ["counter-output.children"]}`)
- `updated_by`: props of this component that callbacks write, and what causes
  them (`{"prop": "children", "from": ["counter-btn.n_clicks"]}`)

**snapshot (flat)** — the same information as one entry per component, with a
`role` (`input`, `output`, `state`, or `static`) and `updated_props` for outputs.

Add `--frontend` when you are working on how the app looks: it keeps the
`style` and `className` props that the default snapshot strips as noise.
`n_clicks`-style props get their starting value (`0`) filled in so an agent
never has to guess it.

**callbacks** — one entry per callback: `output`, `inputs`, `state`, and
`input_values` — the values each input can take, read from its `options` prop.
Callbacks `dij` cannot run (clientside, pattern matching) are marked in `notes`.

**invoke** — the callback's actual output, exactly as the app would render it:
`{"data-graph": {"figure": {...}}}`.

**set** — change one input and see exactly what changed. Runs every callback the
change triggers and reports, per output prop, whether it changed and what it is
now (`before` is included for simple values like text; the full new value is
always in `after`):

```json
{
  "changed": {"data-dropdown.value": {"from": "growth", "to": "margin"}},
  "outputs": [
    {"output": "data-graph.figure", "id": "data-graph", "prop": "figure",
     "changed": true, "after": {"data": [...], "layout": {...}}}
  ],
  "not_run": []
}
```

`not_run` lists callbacks the change triggers but `dij` cannot run (clientside,
pattern matching).

**explore** — try every option of one input and collect all outputs in one go:

```json
[
  {"set": {"data-dropdown.value": "growth"}, "outputs": {"data-graph.figure": {...}}, "not_run": []},
  {"set": {"data-dropdown.value": "margin"}, "outputs": {"data-graph.figure": {...}}, "not_run": []}
]
```

Inputs without a known set of options (like a button's click count) report an
error instead: `no options known for counter-btn.n_clicks`.

**health** — one line per check (`ok`, `warn`, `fail`); exit code 1 if anything
failed, so it can gate a build:

```
ok    app imports and has a layout
ok    3 pages load: /, /counter, /data
ok    every callback input/output id exists on a page
ok    no duplicate ids on a page
ok    every input has a knowable starting value
warn  clientside callbacks cannot be run by dij: _pages_dummy.children
```

## Why not just use Dash's JSON directly?

You can — `dij` is built on it. But on its own the raw JSON leaves work for the
agent every single time. `dij` does that work once, in code:

| With raw Dash JSON | With `dij` |
|---|---|
| Layout is only the shell. To see a page you must hand-build a multi-output callback request with the right pathname. | `--path /data` does the navigation for you. |
| Layout is noisy (styles, class names, namespaces, deep nesting). | Noise removed; only meaningful props kept. |
| Layout doesn't say which components are inputs or outputs. You cross-reference the dependencies list by hand. | Each component is marked `input`, `output`, or both, with the callbacks it's wired to. |
| Props with default values are missing from the layout (e.g. `n_clicks`). You guess the starting value. | Missing props are filled in with their defaults. |
| Building a "run this callback" request is fiddly. I got a 500 doing it by hand. | One flag: `--set data-dropdown.value=margin`. |
| Health is a plain "OK". It does not check pages, ids, or callbacks. | `health` loads every page and checks every callback reference. |
| Clientside callbacks fail with a confusing error when run. | Flagged up front as "cannot run". |

## How it works

Dash apps already speak JSON over HTTP: `_dash-layout`, `_dash-dependencies`, and
`_dash-update-component`. `dij` loads your app module and calls those endpoints on
the app's own Flask server with a test client — no browser, no running server, no
network. Running a callback is a real POST to the real endpoint, so results are
exactly what a browser would get.

## Scope of v1

In: load the app directly from Python, pages, snapshot, callbacks, invoke, health.
Out (later): talking to a running server over HTTP, computing every possible app
state, running pattern-matching callbacks (`MATCH`/`ALL`), Playwright.

## Tests

```sh
uv run pytest
```

The saved JSON in `tests/snapshots/` records what good output looks like. If you
change the output format on purpose, regenerate with:

```sh
DIJ_UPDATE_SNAPSHOTS=1 uv run pytest tests/test_cli.py
```

## Primitives and what to build next

Each command is one small building block: Load (`--app`), List pages, Navigate
(`--path`), Read (`snapshot`), Wiring (`callbacks`), Act (`invoke`, `set`,
`explore`), Verify (`health`). Future candidates: `--url` (talk to a running
server over HTTP instead of loading in-process), `screenshot` (Playwright, for
visual checks).
