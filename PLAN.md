# Plan: `dash-interaction-json` — let an AI agent see a Dash app without a browser

## Context

Today, an AI agent building a Dash app has to use Playwright and screenshots to see
what it built. That is slow and fuzzy.

Dash already has a hidden JSON API on the server side. I tested it on our app. It works
with no browser and no running server:

| Ask the app for… | You get… |
|---|---|
| its layout | the whole component tree as JSON |
| its dependencies | every callback: what goes in, what comes out |
| "run this callback" | the callback's output, as JSON |

Annoyances the library fixes for the agent:
- The raw layout JSON is noisy (styles, class names, deep nesting).
- For multi-page apps, the layout call only returns the shell. The page content
  must be fetched separately by "navigating" to the path.
- The "run this callback" request is easy to get wrong (the body shape changes for
  callbacks with several outputs).

Goal: a small Python library plus a command-line tool, `dij`. An agent can point it at
a Dash app and quickly read the UI, see the callbacks, run a callback, and check the
app is healthy. Playwright support can be added later.

### Why not just use Dash's JSON directly?

You can, and this library is built on it. But on its own the raw JSON leaves work for
the agent every single time. `dij` does that work once, in code: it navigates to pages,
removes noise, marks inputs and outputs, fills in default values, builds callback
requests correctly, and adds real health checks. The full side-by-side comparison
goes in the README (see step 8).

## Scope (tight for v1)

In:
- Load the app directly from Python (no server needed)
- Show pages, UI snapshot, callbacks, run a callback, health check
- Dash 4 only
- Golden-file tests that show what good output looks like

Out (later):
- Talking to a running server over HTTP
- Computing every possible app state
- Pattern-matching callbacks (`MATCH`/`ALL` ids): listed, but cannot be run
- Playwright

## Approach

### Project layout
```
src/dash_interaction_json/
  load.py      # import the app, talk to it (layout, dependencies, run callback)
  layout.py    # clean up the component tree, mark inputs/outputs
  callbacks.py # turn dependencies into a simple list
  invoke.py    # build the "run this callback" request correctly
  health.py    # the checks
  cli.py       # the `dij` command
examples/      # our current app.py + pages/ move here; also used by the tests
tests/
  snapshots/   # saved JSON output, so you can see and tweak what "good" looks like
```

### Commands
```
dij pages
dij snapshot --path /data                              # tree format by default
dij snapshot --path /data --format flat
dij callbacks
dij invoke --output data-graph.figure --set data-dropdown.value=margin
dij health

# Only when the app is somewhere other than ./app.py:
dij --app examples.app:app snapshot --path /data
```

**Which app?** By default `dij` opens `app.py` in the current folder and uses the
variable called `app` — the usual way a Dash app is started. If there is no `app.py`,
or you want a different file, pass `--app examples.app:app` ("open
`examples/app.py`, take the variable called `app`").

### Primitives

Each command is one small building block (a primitive). Everything else, including
Playwright later, is built by combining these:

| Primitive | Command | Answers the question |
|---|---|---|
| Load | `--app` (optional; defaults to `./app.py`) | "Which app am I looking at?" |
| List pages | `pages` | "Where can I go?" |
| Navigate | `--path` | "Show me this page" |
| Read | `snapshot` | "What is on the screen, and what can I interact with?" |
| Wiring | `callbacks` | "When I change X, what updates?" |
| Act | `invoke` | "If I set X to this, what comes out?" |
| Verify | `health` | "Is the app put together correctly?" |

After v1 ships, the next step is to review this list and pick new primitives to add.
Candidates: `set` (change a value and show exactly what changed), `explore` (try every
option of a dropdown and collect the results), `screenshot` (Playwright, for visual
checks).

### What the output looks like

**Pages**
```json
["/", "/counter", "/data"]
```

**Snapshot, tree format (the default)** — same shape as the page, noise removed, inputs and outputs marked:
```json
{"type": "Div", "children": [
  {"type": "H1", "text": "Data"},
  {"type": "Dropdown", "id": "data-dropdown", "value": "growth",
   "options": ["growth", "margin"], "triggers": ["data-graph.figure"]},
  {"type": "Graph", "id": "data-graph", "updated_by": ["data-graph.figure"]}
]}
```

**Snapshot, flat format** (`--format flat`) — one entry per component with an id:
```json
[
 {"id": "data-dropdown", "type": "Dropdown", "role": "input", "value": "growth",
  "options": ["growth", "margin"], "callbacks": ["data-graph.figure"]},
 {"id": "data-graph", "type": "Graph", "role": "output", "updated_props": ["figure"],
  "callbacks": ["data-graph.figure"]}
]
```

**Callbacks** — one entry per callback, with the values each input can take:
```json
[{"output": "data-graph.figure",
  "inputs": [{"id": "data-dropdown", "prop": "value"}],
  "state": [],
  "input_values": {"data-dropdown.value": ["growth", "margin"]},
  "clientside": false}]
```
`input_values` comes from the `options` or `values` prop on the input component.
If the component has no options, it is left out.

**Invoke** — the callback's result:
```json
{"data-graph": {"figure": {"data": [...], "layout": {...}}}}
```

**Health** — a list of pass/fail lines. Exit code 1 if anything fails:
```
ok    app imports and has a layout
ok    3 pages load: /, /counter, /data
ok    every callback input/output id exists on a page
ok    no duplicate ids on a page
warn  clientside callbacks cannot be run by dij (none found)
```

## Files to change
- `pyproject.toml` — make it a package, add `dij` command, add `pytest`
- `app.py`, `pages/` → move to `examples/`
- New files in `src/dash_interaction_json/` and `tests/` as above

## Reuse
- Dash's own internals (`page_registry`, `_callback_list`, `inputs_to_dict`) — not reimplemented
- Our existing app as the test app (counter = simple, data = dropdown + graph)
- Existing ruff and ty setup

## Steps
- [ ] 1. Restructure: `src/` package, move app to `examples/`, add pytest, keep ruff/ty clean
- [ ] 2. `load.py`: open the app, get layout for a page (including the navigation step)
- [ ] 3. `layout.py` + `snapshot` command, tree and flat formats
- [ ] 4. `callbacks.py` + `callbacks` command, with `input_values`
- [ ] 5. `invoke.py` + `invoke` command
- [ ] 6. `health.py` + `health` command, with exit codes
- [ ] 7. Golden snapshot tests in `tests/snapshots/`; review the saved JSON with Adam
- [ ] 8. README: install, the commands, what each output means, and this "raw Dash JSON vs `dij`" table:

  | With raw Dash JSON | With `dij` |
  |---|---|
  | Layout is only the shell. To see a page you must hand-build a multi-output callback request with the right pathname. | `--path /data` does the navigation for you. |
  | Layout is noisy (styles, class names, namespaces, deep nesting). | Noise removed; only meaningful props kept. |
  | Layout doesn't say which components are inputs or outputs. You cross-reference the dependencies list by hand. | Each component is marked `input`, `output`, or both, with the callbacks it's wired to. |
  | Props with default values are missing from the layout (e.g. `n_clicks`). You guess the starting value. | Missing props are filled in with their defaults. |
  | Building a "run this callback" request is fiddly. I got a 500 doing it by hand. | One flag: `--set data-dropdown.value=margin`. |
  | Health is a plain "OK". It does not check pages, ids, or callbacks. | `health` loads every page and checks every callback reference. |
  | Clientside callbacks fail with a confusing error when run. | Flagged up front as "cannot run". |
- [ ] 9. Review the primitives list with Adam and choose which to build next

## Verification
- `uv run pytest` passes; saved JSON matches; a purposely broken example fails `health`
- `uv run dij snapshot --path /data --app examples.app:app` runs in under a second
- `uv run ruff check .` and `uv run ty check` are clean
