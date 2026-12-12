"""Executable architectural and coding-standards checks from .agents/STANDARDS.md."""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parent.parent / "src" / "dash_flow"
DIVIDER_RE = re.compile(r"^\s*#\s*[-=]{3,}")

# Unidirectional package layers (lower layers must never import higher ones).
PACKAGE_LAYERS: dict[str, int] = {
    "dash_flow.errors": 0,
    "dash_flow.config": 0,
    "dash_flow.parse": 0,
    "dash_flow.types": 1,
    "dash_flow.layout": 1,
    "dash_flow.client": 2,
    "dash_flow.engine": 2,
    "dash_flow.inspect": 2,
    "dash_flow.commands": 3,
    "dash_flow.daemon": 3,
    "dash_flow.testing": 3,
    "dash_flow": 4,
    "dash_flow.__main__": 4,
    "dash_flow.cli": 4,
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


def _package_key(module_name: str) -> str:
    parts = module_name.split(".")
    if len(parts) <= 2:
        return module_name
    return f"{parts[0]}.{parts[1]}"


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


def test_no_cross_package_private_imports() -> None:
    violations: list[str] = []
    for path in _src_files():
        src_pkg = _package_key(_module_name(path))
        tree, _ = _parse_module(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if not (node.module and node.module.startswith("dash_flow")):
                continue
            if _package_key(node.module) == src_pkg:
                continue
            for alias in node.names:
                if alias.name.startswith("_") and not alias.name.startswith("__"):
                    violations.append(
                        f"{_rel(path)}:{node.lineno} cross-package private import "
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
                    f"{_rel(path)}:{node.lineno} raise a DashFlowError subclass "
                    "instead of RuntimeError"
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


def test_package_layering_is_unidirectional() -> None:
    graph = _internal_import_graph()
    packages = {_package_key(mod) for mod in graph}
    unclassified = sorted(packages - set(PACKAGE_LAYERS))
    assert not unclassified, f"Unclassified packages (add to PACKAGE_LAYERS): {unclassified}"

    stale = sorted(set(PACKAGE_LAYERS) - packages)
    assert not stale, f"Stale packages in PACKAGE_LAYERS: {stale}"

    violations = [
        f"{mod} (layer {PACKAGE_LAYERS[_package_key(mod)]}) must not import "
        f"{dep} (layer {PACKAGE_LAYERS[_package_key(dep)]})"
        for mod, deps in sorted(graph.items())
        for dep in sorted(deps)
        if PACKAGE_LAYERS[_package_key(mod)] < PACKAGE_LAYERS[_package_key(dep)]
    ]
    assert not violations, "\n".join(violations)
