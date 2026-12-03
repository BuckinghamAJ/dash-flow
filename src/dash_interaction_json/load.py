"""Open a Dash app in-process and talk to it through Dash's own JSON endpoints.

No browser, no server: the app's Flask instance is driven with a test client,
so every operation is a plain function call that returns JSON.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import dash


def _check(resp: Any, what: str) -> Any:
    if resp.status_code != 200:
        raise RuntimeError(f"{what} failed ({resp.status_code}): {_server_error(resp)}")
    return resp


@dataclass
class AppSession:
    """A loaded Dash app plus everything needed to query it."""

    app: dash.Dash

    def __post_init__(self) -> None:
        self._client = self.app.server.test_client()

    # -- raw transport -----------------------------------------------------

    def dependencies(self) -> list[dict[str, Any]]:
        """Every registered callback: output, inputs, state, flags."""
        return _check(self._client.get("/_dash-dependencies"), "reading callbacks").get_json()

    def raw_layout(self, path: str = "/") -> Any:
        """The layout the app serves. For multi-page apps this is only the shell."""
        return _check(
            self._client.get(f"/_dash-layout?path={path}"), f"reading layout {path}"
        ).get_json()

    def call_callback(
        self,
        output: str,
        inputs: list[dict[str, Any]],
        state: list[dict[str, Any]],
        changed: list[str],
    ) -> Any:
        """POST one callback to /_dash-update-component and return its response.

        `inputs`/`state` are already-shaped component dicts including `value`.
        Raises RuntimeError with the server's message on failure.
        """
        outputs = parse_output(output)
        if len(outputs) == 1:
            outputs = outputs[0]  # single-output callbacks expect a dict
        body = {
            "output": output,
            "outputs": outputs,
            "inputs": inputs,
            "state": state,
            "changedPropIds": changed,
        }
        resp = self._client.post("/_dash-update-component", json=body)
        if resp.status_code != 200:
            detail = _server_error(resp)
            raise RuntimeError(f"callback {output} failed ({resp.status_code}): {detail}")
        return resp.get_json()

    # -- derived queries ---------------------------------------------------

    def pages(self) -> list[dict[str, Any]]:
        """Registered pages (dash.page_registry), sorted by path."""
        return sorted(dash.page_registry.values(), key=lambda p: p["path"])

    def find_callback(self, output: str | None = None) -> dict[str, Any]:
        """Find a callback by its output id. Substring match on the output string.

        With no argument, returns the internal multi-page navigation callback
        (the one that fills `_pages_content`), or raises if there is none.
        """
        deps = self.dependencies()
        if output is None:
            for dep in deps:
                if "_pages_content" in dep["output"]:
                    return dep
            raise RuntimeError("no pages callback: this is not a multi-page app")
        matches = [d for d in deps if output in d["output"]]
        if not matches:
            raise RuntimeError(f"no callback found for output {output!r}")
        if len(matches) > 1:
            names = ", ".join(d["output"] for d in matches)
            raise RuntimeError(f"output {output!r} is ambiguous: {names}")
        return matches[0]

    def page_layout(self, path: str = "/") -> Any:
        """The layout of one page, resolved by navigating (running the pages
        callback with the pathname). Falls back to the raw layout for
        single-page apps."""
        try:
            nav = self.find_callback()
        except RuntimeError:
            return self.raw_layout(path)

        inputs = [
            {"id": "_pages_location", "property": "pathname", "value": path},
            {"id": "_pages_location", "property": "search", "value": ""},
        ]
        state: list[dict[str, Any]] = []
        resp = self.call_callback(
            nav["output"],
            inputs=inputs,
            state=state,
            changed=["_pages_location.pathname"],
        )
        return resp["response"]["_pages_content"]["children"]


def _server_error(resp: Any) -> str:
    """Best-effort human-readable message from a failed callback response."""
    try:
        data = resp.get_json()
        if isinstance(data, dict):
            # Dash sends {"error": ...} or {"message": ...}; keep it short.
            for key in ("message", "error", "detail"):
                if key in data:
                    return str(data[key])[:500]
            return json.dumps(data)[:500]
    except Exception:  # noqa: BLE001 - any parse failure falls back to raw text
        pass
    return (resp.get_data(as_text=True) or "")[:500]


def parse_output(output: str) -> list[dict[str, str]]:
    """`"..a.children..b.figure.."` -> [{"id": "a", "property": "children"}, ...]

    Single outputs (`"a.children"`) become a one-element list.
    """
    # Splitting "..a.children...b.data.." on ".." leaves a stray leading dot
    # on segments that follow the three-dot separator.
    parts = [p for p in (x.lstrip(".") for x in output.split("..")) if p]
    out = []
    for part in parts:
        id_, _, prop = part.rpartition(".")
        out.append({"id": id_ or part, "property": prop or "children"})
    return out


def load_app(spec: str | None = None) -> dash.Dash:
    """Import the app and return its Dash instance.

    `spec` is "module:variable" or "path/to/file.py:variable".
    Default: `app.py` in the current folder, variable `app`.
    """
    variable = "app"
    if spec and ":" in spec:
        spec, _, variable = spec.rpartition(":")
    if not spec:
        if not Path("app.py").is_file():
            raise RuntimeError(
                "no app.py in the current folder; pass --app MODULE:VAR, "
                "e.g. --app examples.app:app"
            )
        spec = "app.py"

    module = _import_spec(spec)
    obj = getattr(module, variable, None)
    if not isinstance(obj, dash.Dash):
        raise RuntimeError(
            f"{spec}:{variable} is not a Dash app"
            + ("" if obj is None else f" (got {type(obj).__name__})")
        )
    return obj


def _import_spec(spec: str):
    """Import by module path or by file path (with or without .py)."""
    name = spec.removesuffix(".py")
    candidate = Path(spec)
    if candidate.suffix == ".py" or candidate.is_file():
        return _import_file(candidate)
    # Module-style spec: the app's folder must be importable even when dij
    # runs from an installed console script.
    cwd = str(Path.cwd())
    if cwd not in sys.path:
        sys.path.insert(0, cwd)
    return importlib.import_module(name)


def _import_file(path: Path):
    path = path.resolve()
    module_name = f"dij_user_app_{path.stem}"
    sys.path.insert(0, str(path.parent))
    file_spec = importlib.util.spec_from_file_location(module_name, path)
    if file_spec is None or file_spec.loader is None:
        raise RuntimeError(f"cannot import {path}")
    module = importlib.util.module_from_spec(file_spec)
    sys.modules[module_name] = module
    file_spec.loader.exec_module(module)
    return module


def session(spec: str | None = None) -> AppSession:
    """Load the app spec and return a ready AppSession."""
    return AppSession(load_app(spec))
