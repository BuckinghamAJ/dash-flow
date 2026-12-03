"""Open a Dash app in-process and talk to it through Dash's own JSON endpoints.

No browser, no server: the app's Flask instance is driven with a test client,
so every operation is a plain function call that returns typed models.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import dash

from .models import (
    CallbackBody,
    CallbackResponse,
    CallbackSpec,
    Children,
    ComponentNode,
    HttpResponse,
    InputRef,
    JsonValue,
    PageInfo,
    parse_tree,
)


def _check(resp: HttpResponse, what: str) -> HttpResponse:
    if resp.status_code != 200:
        raise RuntimeError(f"{what} failed ({resp.status_code}): {_server_error(resp)}")
    return resp


def _server_error(resp: HttpResponse) -> str:
    """Best-effort human-readable message from a failed response."""
    try:
        data = resp.get_json()
    except Exception:  # noqa: BLE001 - any parse failure falls back to raw text
        data = None
    if isinstance(data, dict):
        for key in ("message", "error", "detail"):
            if key in data:
                return str(data[key])[:500]
        return json.dumps(data)[:500]
    return (resp.get_data(as_text=True) or "")[:500]


@dataclass
class AppSession:
    """A loaded Dash app plus everything needed to query it."""

    app: dash.Dash

    def __post_init__(self) -> None:
        self._client = self.app.server.test_client()

    def dependencies(self) -> list[CallbackSpec]:
        """Every registered callback: output, inputs, state, flags."""
        raw = _check(self._client.get("/_dash-dependencies"), "reading callbacks").get_json()
        return [CallbackSpec.model_validate(dep) for dep in _as_list(raw)]

    def raw_layout(self, path: str = "/") -> ComponentNode:
        """The layout the app serves. For multi-page apps this is only the shell."""
        raw = _check(
            self._client.get(f"/_dash-layout?path={path}"), f"reading layout {path}"
        ).get_json()
        tree = parse_tree(raw)
        if not isinstance(tree, ComponentNode):
            raise RuntimeError("layout is not a single component")
        return tree

    def call_callback(self, body: CallbackBody) -> CallbackResponse:
        """POST one callback to /_dash-update-component."""
        resp = self._client.post("/_dash-update-component", json=body.to_wire())
        if resp.status_code != 200:
            detail = _server_error(resp)
            raise RuntimeError(f"callback {body.output} failed ({resp.status_code}): {detail}")
        payload = resp.get_json()
        if not isinstance(payload, dict):
            raise RuntimeError(f"callback {body.output} returned no JSON object")
        return CallbackResponse.model_validate(payload)

    def pages(self) -> list[PageInfo]:
        """Registered pages (dash.page_registry), sorted by path."""
        infos = [
            PageInfo(
                path=page["path"],
                module=page["module"],
                title=page.get("title"),
            )
            for page in dash.page_registry.values()
        ]
        return sorted(infos, key=lambda info: info.path)

    def find_callback(self, output: str | None = None) -> CallbackSpec:
        """Find a callback by its output id. Substring match on the output string.

        With no argument, returns the internal multi-page navigation callback
        (the one that fills `_pages_content`), or raises if there is none.
        """
        deps = self.dependencies()
        if output is None:
            for dep in deps:
                if "_pages_content" in dep.output:
                    return dep
            raise RuntimeError("no pages callback: this is not a multi-page app")
        matches = [dep for dep in deps if output in dep.output]
        if not matches:
            raise RuntimeError(f"no callback found for output {output!r}")
        if len(matches) > 1:
            names = ", ".join(dep.output for dep in matches)
            raise RuntimeError(f"output {output!r} is ambiguous: {names}")
        return matches[0]

    def page_layout(self, path: str = "/") -> Children:
        """The layout of one page, resolved by navigating (running the pages
        callback with the pathname). Falls back to the raw layout for
        single-page apps."""
        try:
            nav = self.find_callback()
        except RuntimeError:
            return self.raw_layout(path)

        inputs = (
            InputRef(id="_pages_location", prop="pathname", value=path),
            InputRef(id="_pages_location", prop="search", value=""),
        )
        body = CallbackBody(
            output=nav.output,
            inputs=inputs,
            state=(),
            changed_prop_ids=("_pages_location.pathname",),
        )
        response = self.call_callback(body)
        page = response.outputs.get("_pages_content")
        content = page.get("children") if isinstance(page, dict) else None
        return parse_tree(content)


def _as_list(raw: JsonValue) -> list[JsonValue]:
    if not isinstance(raw, list):
        raise RuntimeError("expected a JSON list")
    return raw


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
    candidate = Path(spec)
    if candidate.suffix == ".py" or candidate.is_file():
        return _import_file(candidate)
    # Module-style spec: the app's folder must be importable even when dij
    # runs from an installed console script.
    cwd = str(Path.cwd())
    if cwd not in sys.path:
        sys.path.insert(0, cwd)
    return importlib.import_module(spec)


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
