"""Talk to a Dash app through Dash's own JSON endpoints, two ways.

In-process: the app's Flask instance is driven with a test client, so every
operation is a plain function call. Attached: the same three endpoints are
called over HTTP on a running server. Both speak the same small protocol, so
everything above `AppSession` works either way.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import sys
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast

import dash
from flask.testing import FlaskClient
from pydantic_core import from_json, to_json
from werkzeug.test import TestResponse

from dash_flow.config import Config
from dash_flow.errors import (
    AppLoadError,
    CallbackNotFoundError,
    DashFlowError,
    ParseError,
    TransportError,
)
from dash_flow.models import (
    CallbackBody,
    CallbackIndex,
    CallbackResponse,
    CallbackSpec,
    Children,
    ComponentNode,
    JsonObj,
    JsonValue,
    PageInfo,
    PropRef,
    iter_nodes,
    parse_tree,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class HttpResult:
    """One response from the app, however it was reached."""

    status_code: int
    data: bytes

    def get_json(self) -> JsonValue:
        return cast("JsonValue", from_json(self.data))


class Transport(Protocol):
    """How an AppSession reaches the app: Flask test client or real HTTP."""

    def get(self, path: str) -> HttpResult: ...

    def post(self, path: str, body: JsonObj) -> HttpResult: ...


@dataclass(frozen=True, slots=True)
class InProcessTransport:
    """In-process: the app's own Flask test client."""

    client: FlaskClient

    def get(self, path: str) -> HttpResult:
        return self._to_result(self.client.get(path))

    def post(self, path: str, body: JsonObj) -> HttpResult:
        return self._to_result(
            self.client.post(path, data=to_json(body), content_type="application/json")
        )

    @staticmethod
    def _to_result(response: TestResponse) -> HttpResult:
        return HttpResult(response.status_code, response.get_data())


@dataclass(frozen=True, slots=True)
class _HttpTransport:
    """Attached: real HTTP to a running Dash server."""

    base_url: str
    timeout: float = 30.0

    def get(self, path: str) -> HttpResult:
        return self._request(path)

    def post(self, path: str, body: JsonObj) -> HttpResult:
        return self._request(path, method="POST", data=to_json(body))

    def _request(self, path: str, method: str = "GET", data: bytes | None = None) -> HttpResult:
        headers = {"Content-Type": "application/json"} if data else {}
        request = urllib.request.Request(
            self.base_url + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return HttpResult(response.status, response.read())
        except urllib.error.HTTPError as error:
            return HttpResult(error.code, error.read())
        except urllib.error.URLError as error:
            raise TransportError(f"cannot reach {self.base_url}: {error.reason}") from error


def _check(resp: HttpResult, what: str) -> HttpResult:
    if resp.status_code != 200:
        raise TransportError(f"{what} failed ({resp.status_code}): {_server_error(resp)}")
    return resp


def _server_error(resp: HttpResult) -> str:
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
    return resp.data.decode(errors="replace")[:500]


@dataclass(frozen=True, slots=True)
class AppSession:
    """A Dash app plus everything needed to query it.

    `app` is the imported module only for in-process sessions; over HTTP some
    things (the page registry) are not reachable.
    """

    client: Transport
    app: dash.Dash | None = None
    _deps_cache: tuple[CallbackSpec, ...] | None = field(
        default=None, init=False, repr=False, compare=False
    )
    _index_cache: CallbackIndex | None = field(default=None, init=False, repr=False, compare=False)
    _nav_cache: CallbackSpec | None = field(default=None, init=False, repr=False, compare=False)
    _nav_checked: bool = field(default=False, init=False, repr=False, compare=False)

    def dependencies_tuple(self) -> tuple[CallbackSpec, ...]:
        """Cached tuple of registered callbacks (avoids repeated WSGI fetches and validation)."""
        if self._deps_cache is not None:
            return self._deps_cache
        raw = _check(self.client.get("/_dash-dependencies"), "reading callbacks").get_json()
        specs = tuple(CallbackSpec.model_validate(dep) for dep in _as_list(raw))
        # Internal cache on frozen session; app callback graph is immutable per session.
        object.__setattr__(self, "_deps_cache", specs)
        return specs

    def callback_index(self) -> CallbackIndex:
        """Cached trigger, mount, and state index built from `dependencies_tuple()`."""
        if self._index_cache is not None:
            return self._index_cache
        index = CallbackIndex.from_deps(self.dependencies_tuple())
        # Internal cache on frozen session; app callback graph is immutable per session.
        object.__setattr__(self, "_index_cache", index)
        return index

    def dependencies(self) -> list[CallbackSpec]:
        """Every registered callback: output, inputs, state, flags."""
        return list(self.dependencies_tuple())

    def raw_layout(self, path: str = "/") -> ComponentNode:
        """The layout the app serves. For multi-page apps this is only the shell."""
        raw = _check(
            self.client.get(f"/_dash-layout?path={path}"), f"reading layout {path}"
        ).get_json()
        tree = parse_tree(raw)
        if not isinstance(tree, ComponentNode):
            raise ParseError("layout is not a single component")
        return tree

    def call_callback(self, body: CallbackBody) -> CallbackResponse:
        """POST one callback to /_dash-update-component."""
        resp = self.client.post("/_dash-update-component", body.to_wire())
        if resp.status_code == 204:
            return CallbackResponse.model_construct(outputs={}, prevented=True)
        if resp.status_code != 200:
            detail = _server_error(resp)
            raise TransportError(f"callback {body.output} failed ({resp.status_code}): {detail}")
        payload = resp.get_json()
        if not isinstance(payload, dict):
            raise ParseError(f"callback {body.output} returned no JSON object")
        response_data = payload.get("response")
        if isinstance(response_data, dict):
            return CallbackResponse.model_construct(outputs=response_data, prevented=False)
        return CallbackResponse.model_validate(payload)

    def pages(self) -> list[PageInfo]:
        """Registered pages (dash.page_registry), sorted by path."""
        if self.app is None:
            raise AppLoadError(
                "page listing needs the app imported in-process (--app); "
                "a running server does not expose its page registry"
            )
        if not getattr(self.app, "use_pages", False):
            return []
        infos = [
            PageInfo(
                path=page["path"],
                module=page["module"],
                title=page.get("title"),
            )
            for page in dash.page_registry.values()
        ]
        return sorted(infos, key=lambda info: info.path)

    def is_multi_page(self) -> bool:
        """Whether the app uses Dash's multi-page `_pages_content` callback."""
        if self._nav_checked:
            return self._nav_cache is not None
        try:
            self.find_callback()
        except CallbackNotFoundError:
            return False
        return True

    def find_callback(self, output: str | None = None) -> CallbackSpec:
        """Find a callback by its output id. Exact match first, then substring.

        With no argument, returns the internal multi-page navigation callback
        (the one that fills `_pages_content`), or raises if there is none.
        """
        deps = self.dependencies_tuple()
        if output is None:
            if not self._nav_checked:
                nav = next((dep for dep in deps if "_pages_content" in dep.output), None)
                # Internal cache on frozen session to avoid rescanning dependencies.
                object.__setattr__(self, "_nav_cache", nav)
                object.__setattr__(self, "_nav_checked", True)
            if self._nav_cache is None:
                raise CallbackNotFoundError("no pages callback: this is not a multi-page app")
            return self._nav_cache
        matches: list[CallbackSpec] = []
        for dep in deps:
            if dep.output == output:
                return dep
            if output in dep.output:
                matches.append(dep)
        if not matches:
            raise CallbackNotFoundError(f"no callback found for output {output!r}")
        if len(matches) > 1:
            names = ", ".join(dep.output for dep in matches)
            raise CallbackNotFoundError(f"output {output!r} is ambiguous: {names}")
        return matches[0]

    def all_page_paths(self) -> list[str]:
        """Every page path we can reach.

        In-process this is the page registry (or `["/"]` for single-page apps).
        Over HTTP the registry is not reachable, so paths are discovered from
        `href` links in the layouts.
        """
        if self.app is not None:
            pages = self.pages()
            return [page.path for page in pages] if pages else ["/"]
        seen: set[str] = {"/"}
        queue = deque(["/"])
        found: list[str] = []
        while queue:
            path = queue.popleft()
            if path == "/":
                tree = self.page_layout(path)
            else:
                try:
                    tree = self.page_layout(path)
                except DashFlowError as error:
                    logger.warning("skipping unreachable page %s: %s", path, error)
                    continue
            found.append(path)
            for node in iter_nodes(tree):
                href = node.props.get("href")
                if not isinstance(href, str) or not href.startswith("/"):
                    continue
                target = href.split("?")[0]
                if target not in seen:
                    seen.add(target)
                    queue.append(target)
        return sorted(found)

    def page_layout(self, path: str = "/") -> Children:
        """The layout of one page, resolved by navigating (running the pages
        callback with the pathname). Falls back to the raw layout for
        single-page apps."""
        try:
            nav = self.find_callback()
        except CallbackNotFoundError:
            return self.raw_layout(path)

        inputs = (
            PropRef.model_construct(id="_pages_location", prop="pathname", value=path),
            PropRef.model_construct(id="_pages_location", prop="search", value=""),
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
        raise ParseError("expected a JSON list")
    return raw


def load_app(spec: str | None = None) -> dash.Dash:
    """Import the app and return its Dash instance.

    `spec` is "module:variable" or "path/to/file.py:variable".
    Default: `DASH_FLOW_APP` / `[tool.dash-flow].app`, else `app.py` in the current folder.
    """
    effective_spec = spec if spec is not None else Config.load().app
    variable = "app"
    if effective_spec and ":" in effective_spec:
        effective_spec, _, variable = effective_spec.rpartition(":")
    if not effective_spec:
        if not Path("app.py").is_file():
            raise AppLoadError(
                "no app.py in the current folder; pass --app MODULE:VAR, "
                "e.g. --app examples.app:app"
            )
        effective_spec = "app.py"

    module = _import_spec(effective_spec)
    obj = getattr(module, variable, None)
    if not isinstance(obj, dash.Dash):
        raise AppLoadError(
            f"{effective_spec}:{variable} is not a Dash app"
            + ("" if obj is None else f" (got {type(obj).__name__})")
        )
    return obj


def _import_spec(spec: str) -> ModuleType:
    """Import by module path or by file path (with or without .py)."""
    candidate = Path(spec)
    if candidate.suffix == ".py" or candidate.is_file():
        return _import_file(candidate)
    # Module-style spec: the app's folder must be importable even when dash-flow
    # runs from an installed console script.
    cwd = str(Path.cwd())
    if cwd not in sys.path:
        sys.path.insert(0, cwd)
    return importlib.import_module(spec)


def _import_file(path: Path) -> ModuleType:
    path = path.resolve()
    if not path.is_file():
        raise AppLoadError(
            f"cannot find {path}; pass --app MODULE:VAR, e.g. --app examples.app:app"
        )
    module_name = f"dash_flow_user_app_{path.stem}"
    parent = str(path.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    file_spec = importlib.util.spec_from_file_location(module_name, path)
    if file_spec is None or file_spec.loader is None:
        raise AppLoadError(f"cannot import {path}")
    module = importlib.util.module_from_spec(file_spec)
    sys.modules[module_name] = module
    file_spec.loader.exec_module(module)
    return module


def from_app(app: dash.Dash) -> AppSession:
    """Wrap an already-imported Dash instance in an in-process AppSession."""
    return AppSession(client=InProcessTransport(app.server.test_client()), app=app)


def session(spec: str | None = None) -> AppSession:
    """Load the app spec and return a ready AppSession (in-process)."""
    return from_app(load_app(spec))


def attach(url: str, *, timeout: float | None = None) -> AppSession:
    """Connect to a running Dash server over HTTP."""
    effective_timeout = timeout if timeout is not None else Config.load().http_timeout
    return AppSession(client=_HttpTransport(url.rstrip("/"), timeout=effective_timeout))
