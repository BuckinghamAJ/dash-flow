"""Executable architectural and coding-standards checks from .pi/STANDARDS.md.

These tests enforce the project rules that Ruff and Ty cannot check directly,
so `uv run pytest` acts as a concrete standards gate for both humans and agents.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parent.parent / "src" / "dash_interaction_json"
DIVIDER_RE = re.compile(r"^\s*#\s*[-=]{3,}")

# Centralized opt-out allowlists: adding an exception requires modifying this file
# explicitly rather than slipping an inline comment into src/.
ALLOWED_MUTABLE_DATACLASSES: frozenset[tuple[str, str]] = frozenset(
    {
        ("dash_interaction_json/layout.py", "_RoleBuilder"),
        ("dash_interaction_json/daemon/state.py", "DaemonState"),
    }
)

ALLOWED_EXTRA_MODELS: frozenset[tuple[str, str]] = frozenset(
    {
        ("dash_interaction_json/models.py", "CallbackSpec"),
        ("dash_interaction_json/models.py", "CallbackResponse"),
    }
)

# Unidirectional architectural layers (lower layers must never import higher ones).
MODULE_LAYERS: dict[str, int] = {
    "dash_interaction_json.errors": 0,
    "dash_interaction_json.config": 0,
    "dash_interaction_json.models": 0,
    "dash_interaction_json.load": 1,
    "dash_interaction_json.layout": 1,
    "dash_interaction_json.callbacks": 1,
    "dash_interaction_json.invoke": 1,
    "dash_interaction_json.health": 1,
    "dash_interaction_json.state": 1,
    "dash_interaction_json.commands": 2,
    "dash_interaction_json.daemon": 2,
    "dash_interaction_json.daemon.__main__": 2,
    "dash_interaction_json.daemon.client": 2,
    "dash_interaction_json.daemon.discovery": 2,
    "dash_interaction_json.daemon.protocol": 2,
    "dash_interaction_json.daemon.serve": 2,
    "dash_interaction_json.daemon.server": 2,
    "dash_interaction_json.daemon.state": 2,
    "dash_interaction_json.testing": 2,
    "dash_interaction_json.testing.flow": 2,
    "dash_interaction_json.testing.steps": 2,
    "dash_interaction_json.testing.plugin": 2,
    "dash_interaction_json": 3,
    "dash_interaction_json.__main__": 3,
    "dash_interaction_json.cli": 3,
}


def _src_files() -> list[Path]:
    return sorted(SRC_ROOT.rglob("*.py"))


def _parse_module(path: Path) -> tuple[ast.Module, list[str]]:
    text = path.read_text(encoding="utf-8")
    return ast.parse(text, filename=str(path)), text.splitlines()


def _rel(path: Path) -> str:
    return str(path.relative_to(SRC_ROOT.parent))


def _module_name(path: Path) -> str:
    rel = path.relative_to(SRC_ROOT.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _is_dataclass_decorator(node: ast.expr) -> tuple[bool, dict[str, ast.expr]]:
    if isinstance(node, ast.Name) and node.id == "dataclass":
        return True, {}
    if isinstance(node, ast.Call):
        func = node.func
        is_dc = (isinstance(func, ast.Name) and func.id == "dataclass") or (
            isinstance(func, ast.Attribute) and func.attr == "dataclass"
        )
        if is_dc:
            return True, {kw.arg: kw.value for kw in node.keywords if kw.arg is not None}
    return False, {}


def _is_true_const(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def test_dataclasses_are_frozen_with_slots() -> None:
    violations: list[str] = []
    seen_allowed: set[tuple[str, str]] = set()
    for path in _src_files():
        rel_path = _rel(path)
        tree, _ = _parse_module(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for dec in node.decorator_list:
                is_dc, kwargs = _is_dataclass_decorator(dec)
                if not is_dc:
                    continue
                key = (rel_path, node.name)
                if key in ALLOWED_MUTABLE_DATACLASSES:
                    seen_allowed.add(key)
                    continue
                is_frozen = _is_true_const(kwargs.get("frozen"))
                is_slotted = _is_true_const(kwargs.get("slots"))
                if not (is_frozen and is_slotted):
                    violations.append(
                        f"{rel_path}:{node.lineno} class {node.name} must use "
                        "@dataclass(frozen=True, slots=True)"
                    )
    assert not violations, "\n".join(violations)
    stale = ALLOWED_MUTABLE_DATACLASSES - seen_allowed
    assert not stale, f"Stale entries in ALLOWED_MUTABLE_DATACLASSES: {stale}"


def _inherits_base_model(node: ast.ClassDef) -> bool:
    for base in node.bases:
        if isinstance(base, ast.Name) and base.id == "BaseModel":
            return True
        if isinstance(base, ast.Attribute) and base.attr == "BaseModel":
            return True
    return False


def _has_extra_forbid(node: ast.ClassDef) -> bool:
    for stmt in node.body:
        if not isinstance(stmt, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "model_config" for t in stmt.targets):
            continue
        if not isinstance(stmt.value, ast.Call):
            continue
        for kw in stmt.value.keywords:
            if (
                kw.arg == "extra"
                and isinstance(kw.value, ast.Constant)
                and kw.value.value == "forbid"
            ):
                return True
    return False


def test_pydantic_models_forbid_extra() -> None:
    violations: list[str] = []
    seen_allowed: set[tuple[str, str]] = set()
    for path in _src_files():
        rel_path = _rel(path)
        tree, _ = _parse_module(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or not _inherits_base_model(node):
                continue
            key = (rel_path, node.name)
            if key in ALLOWED_EXTRA_MODELS:
                seen_allowed.add(key)
                continue
            if not _has_extra_forbid(node):
                violations.append(
                    f"{rel_path}:{node.lineno} BaseModel {node.name} must set extra='forbid'"
                )
    assert not violations, "\n".join(violations)
    assert seen_allowed == ALLOWED_EXTRA_MODELS, (
        f"Stale entries in ALLOWED_EXTRA_MODELS: {ALLOWED_EXTRA_MODELS - seen_allowed}"
    )


def test_no_scattered_env_access() -> None:
    violations: list[str] = []
    for path in _src_files():
        if path.name == "config.py":
            continue
        tree, _ = _parse_module(path)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "os"
                and node.attr in {"environ", "getenv"}
            ):
                violations.append(
                    f"{_rel(path)}:{node.lineno} os.{node.attr} is only allowed in config.py"
                )
    assert not violations, "\n".join(violations)


def test_no_divider_comments() -> None:
    violations: list[str] = []
    for path in _src_files():
        _, lines = _parse_module(path)
        for lineno, line in enumerate(lines, start=1):
            if DIVIDER_RE.match(line):
                violations.append(f"{_rel(path)}:{lineno} divider comment not allowed")
    assert not violations, "\n".join(violations)


def test_no_cross_module_private_imports() -> None:
    violations: list[str] = []
    for path in _src_files():
        tree, _ = _parse_module(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if not (node.module and node.module.startswith("dash_interaction_json")):
                continue
            for alias in node.names:
                if alias.name.startswith("_") and not alias.name.startswith("__"):
                    violations.append(
                        f"{_rel(path)}:{node.lineno} private import "
                        f"'{alias.name}' from '{node.module}'"
                    )
    assert not violations, "\n".join(violations)


def test_no_bare_runtime_error() -> None:
    violations: list[str] = []
    for path in _src_files():
        tree, _ = _parse_module(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Raise) or node.exc is None:
                continue
            exc = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            if isinstance(exc, ast.Name) and exc.id == "RuntimeError":
                violations.append(
                    f"{_rel(path)}:{node.lineno} raise a DijError subclass instead of RuntimeError"
                )
    assert not violations, "\n".join(violations)


def _resolve_import_targets(node: ast.Import | ast.ImportFrom, known_modules: set[str]) -> set[str]:
    targets: set[str] = set()
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name in known_modules:
                targets.add(alias.name)
        return targets

    mod = node.module or ""
    for alias in node.names:
        candidate = f"{mod}.{alias.name}" if mod else alias.name
        if candidate in known_modules:
            targets.add(candidate)
        elif mod in known_modules:
            targets.add(mod)
    return targets


def _internal_import_graph() -> dict[str, set[str]]:
    paths = _src_files()
    known = {_module_name(path) for path in paths}
    graph: dict[str, set[str]] = {mod: set() for mod in known}
    for path in paths:
        mod = _module_name(path)
        tree, _ = _parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                graph[mod].update(_resolve_import_targets(node, known) - {mod})
    return graph


def test_no_circular_imports() -> None:
    graph = _internal_import_graph()
    unvisited, visiting, done = 0, 1, 2
    state: dict[str, int] = dict.fromkeys(graph, unvisited)
    cycles: list[str] = []

    def visit(mod: str, stack: list[str]) -> None:
        state[mod] = visiting
        for dep in sorted(graph[mod]):
            if state[dep] == visiting:
                start = stack.index(dep)
                cycles.append(" -> ".join([*stack[start:], dep]))
            elif state[dep] == unvisited:
                visit(dep, [*stack, dep])
        state[mod] = done

    for mod in sorted(graph):
        if state[mod] == unvisited:
            visit(mod, [mod])

    assert not cycles, f"Circular imports detected: {cycles}"


def test_module_layering_is_unidirectional() -> None:
    graph = _internal_import_graph()
    unclassified = sorted(set(graph) - set(MODULE_LAYERS))
    assert not unclassified, f"Unclassified modules (add to MODULE_LAYERS): {unclassified}"

    stale = sorted(set(MODULE_LAYERS) - set(graph))
    assert not stale, f"Stale modules in MODULE_LAYERS: {stale}"

    violations = [
        f"{mod} (layer {MODULE_LAYERS[mod]}) must not import {dep} (layer {MODULE_LAYERS[dep]})"
        for mod, deps in sorted(graph.items())
        for dep in sorted(deps)
        if MODULE_LAYERS[mod] < MODULE_LAYERS[dep]
    ]
    assert not violations, "\n".join(violations)
