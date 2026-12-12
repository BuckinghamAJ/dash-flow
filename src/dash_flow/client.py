"""Talk to a Dash app through Dash's own JSON endpoints, in-process or over HTTP."""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import sys
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast

import dash
from flask.testing import FlaskClient
from pydantic_core import from_json, to_json
from werkzeug.test import TestResponse

from dash_flow.config import DEFAULT_MAX_CASCADE_STEPS, Config
from dash_flow.errors import (
    AppLoadError,
    CallbackNotFoundError,
    DashFlowError,
    ParseError,
    TransportError,
)
from dash_flow.layout import (
    Children,
    ComponentNode,
    SessionState,
    extract_props,
    iter_nodes,
    overlay_tree,
    parse_tree,
)
from dash_flow.parse import JsonObj, JsonValue
from dash_flow.types import Callback, CallbackRequest, CallbackResponse, PageInfo, PropRef

logger = logging.getLogger(__name__)

HTTP_TIMEOUT = 30.0


@dataclass(frozen=True, slots=True)
class HttpResult:
    """One response from the app, however it was reached."""

    status_code: int
    data: bytes

    def get_json(self) -> JsonValue:
        return cast("JsonValue", from_json(self.data))


class Transport(Protocol):
    """How an `AppClient` reaches the app: Flask test client or real HTTP."""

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
class HttpTransport:
    """Attached: real HTTP to a running Dash server."""

    base_url: str
    timeout: float = HTTP_TIMEOUT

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
class AppClient:
    """Client for talking to a Dash app and overlaying optional `SessionState`."""

    transport: Transport
    app: dash.Dash | None = None
    state: SessionState = field(default_factory=SessionState)
    max_cascade_steps: int = DEFAULT_MAX_CASCADE_STEPS
    _callbacks_cache: tuple[Callback, ...] | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def with_state(self, state: SessionState) -> AppClient:
        """Return a new `AppClient` sharing transport and cached callbacks with `state`."""
        next_client = AppClient(
            transport=self.transport,
            app=self.app,
            state=state,
            max_cascade_steps=self.max_cascade_steps,
        )
        if self._callbacks_cache is not None:
            # Share immutable callback tuple across stateful views without re-fetching.
            object.__setattr__(next_client, "_callbacks_cache", self._callbacks_cache)
        return next_client

    def callbacks(self) -> tuple[Callback, ...]:
        """Every registered callback: output, inputs, state, flags (cached per client)."""
        if self._callbacks_cache is not None:
            return self._callbacks_cache
        raw = _check(self.transport.get("/_dash-dependencies"), "reading callbacks").get_json()
        parsed = tuple(Callback.model_validate(item) for item in _as_list(raw))
        # Internal cache on frozen AppClient; callback graph is fixed per app instance.
        object.__setattr__(self, "_callbacks_cache", parsed)
        return parsed

    def _raw_shell_layout(self, path: str = "/") -> ComponentNode:
        raw = _check(
            self.transport.get(f"/_dash-layout?path={path}"), f"reading layout {path}"
        ).get_json()
        tree = parse_tree(raw)
        if not isinstance(tree, ComponentNode):
            raise ParseError("layout is not a single component")
        return tree

    def shell_layout(self, path: str = "/") -> ComponentNode:
        """The app shell layout overlaid with `self.state`."""
        return cast("ComponentNode", overlay_tree(self._raw_shell_layout(path), self.state))

    def call_callback(self, request: CallbackRequest) -> CallbackResponse:
        """POST one callback to `/_dash-update-component`."""
        resp = self.transport.post("/_dash-update-component", request.to_wire())
        if resp.status_code == 204:
            return CallbackResponse(outputs={}, prevented=True)
        if resp.status_code != 200:
            detail = _server_error(resp)
            raise TransportError(f"callback {request.output} failed ({resp.status_code}): {detail}")
        return CallbackResponse.from_wire(resp.get_json())

    def pages(self) -> tuple[PageInfo, ...]:
        """Registered pages (`dash.page_registry`), sorted by path."""
        if self.app is None:
            raise AppLoadError(
                "page listing needs the app imported in-process (--app); "
                "a running server does not expose its page registry"
            )
        if not getattr(self.app, "use_pages", False):
            return ()
        infos = [
            PageInfo(
                path=page["path"],
                module=page["module"],
                title=page.get("title"),
            )
            for page in dash.page_registry.values()
        ]
        return tuple(sorted(infos, key=lambda info: info.path))

    def is_multi_page(self) -> bool:
        """Whether the app uses Dash's multi-page `_pages_content` callback."""
        return any("_pages_content" in cb.output for cb in self.callbacks())

    def find_callback(self, output: str | None = None) -> Callback:
        """Find a callback by its output id (exact match first, then substring)."""
        all_callbacks = self.callbacks()
        if output is None:
            nav = next((cb for cb in all_callbacks if "_pages_content" in cb.output), None)
            if nav is None:
                raise CallbackNotFoundError("no pages callback: this is not a multi-page app")
            return nav
        matches: list[Callback] = []
        for cb in all_callbacks:
            if cb.output == output:
                return cb
            if output in cb.output:
                matches.append(cb)
        if not matches:
            raise CallbackNotFoundError(f"no callback found for output {output!r}")
        if len(matches) > 1:
            names = ", ".join(cb.output for cb in matches)
            raise CallbackNotFoundError(f"output {output!r} is ambiguous: {names}")
        return matches[0]

    def all_page_paths(self) -> tuple[str, ...]:
        """Every reachable page path (page registry in-process, `href` crawl over HTTP)."""
        if self.app is not None:
            pages = self.pages()
            return tuple(page.path for page in pages) if pages else ("/",)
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
        return tuple(sorted(found))

    def page_layout(self, path: str = "/") -> Children:
        """Layout of one page overlaid with `self.state`."""
        try:
            nav = self.find_callback()
        except CallbackNotFoundError:
            return overlay_tree(self._raw_shell_layout(path), self.state)

        request = CallbackRequest(
            output=nav.output,
            inputs=(
                PropRef(id="_pages_location", prop="pathname", value=path),
                PropRef(id="_pages_location", prop="search", value=""),
            ),
            state=(),
            changed_prop_ids=("_pages_location.pathname",),
        )
        response = self.call_callback(request)
        page = response.outputs.get("_pages_content")
        content = page.get("children") if isinstance(page, dict) else None
        return overlay_tree(parse_tree(content), self.state)


def _as_list(raw: JsonValue) -> list[JsonValue]:
    if not isinstance(raw, list):
        raise ParseError("expected a JSON list")
    return raw


def load_app(app_target: str | None = None) -> dash.Dash:
    """Import the app and return its `dash.Dash` instance."""
    effective_target = app_target if app_target is not None else Config.load().app
    variable = "app"
    if effective_target and ":" in effective_target:
        effective_target, _, variable = effective_target.rpartition(":")
    if not effective_target:
        if not Path("app.py").is_file():
            raise AppLoadError(
                "no app.py in the current folder; pass --app MODULE:VAR, "
                "e.g. --app examples.app:app"
            )
        effective_target = "app.py"

    module = _import_target(effective_target)
    obj = getattr(module, variable, None)
    if not isinstance(obj, dash.Dash):
        raise AppLoadError(
            f"{effective_target}:{variable} is not a Dash app"
            + ("" if obj is None else f" (got {type(obj).__name__})")
        )
    return obj


def _import_target(target: str) -> ModuleType:
    """Import by module path or by file path (with or without .py)."""
    candidate = Path(target)
    if candidate.suffix == ".py" or candidate.is_file():
        return _import_file(candidate)
    cwd = str(Path.cwd())
    if cwd not in sys.path:
        sys.path.insert(0, cwd)
    return importlib.import_module(target)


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


def from_app(app: dash.Dash, *, max_cascade_steps: int | None = None) -> AppClient:
    """Wrap an already-imported Dash instance in an in-process `AppClient`."""
    steps = max_cascade_steps if max_cascade_steps is not None else Config.load().max_cascade_steps
    return AppClient(
        transport=InProcessTransport(app.server.test_client()),
        app=app,
        max_cascade_steps=steps,
    )


def open_client(
    app_target: str | None = None, *, max_cascade_steps: int | None = None
) -> AppClient:
    """Load `app_target` and return an in-process `AppClient`."""
    return from_app(load_app(app_target), max_cascade_steps=max_cascade_steps)


def connect_url(url: str, *, max_cascade_steps: int | None = None) -> AppClient:
    """Connect to a running Dash server over HTTP."""
    steps = max_cascade_steps if max_cascade_steps is not None else Config.load().max_cascade_steps
    return AppClient(transport=HttpTransport(url.rstrip("/")), max_cascade_steps=steps)


def _iter_component_trees(client: AppClient, *, path: str | None = None) -> Iterator[Children]:
    if path is not None:
        yield client.page_layout(path)
    else:
        for page_path in client.all_page_paths():
            try:
                yield client.page_layout(page_path)
            except DashFlowError as error:
                logger.warning("skipping unreachable page %s: %s", page_path, error)
    if client.is_multi_page():
        yield client.shell_layout(path if path is not None else "/")


def extract_app_props(client: AppClient, *, path: str | None = None) -> dict[str, JsonObj]:
    """`{component_id: props}` for every component on `path` (or every reachable page)."""
    return extract_props(_iter_component_trees(client, path=path))
