"""How a command finds its daemon, and how the daemon spots source changes."""

from __future__ import annotations

import hashlib
import importlib
import os
from pathlib import Path
from tempfile import gettempdir

from .protocol import DaemonInfo


def state_dir() -> Path:
    """$XDG_RUNTIME_DIR/dij if set (Linux), else <tempdir>/dij-<uid>."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(runtime) / "dij" if runtime else Path(gettempdir()) / f"dij-{os.getuid()}"
    base.mkdir(parents=True, exist_ok=True)
    return base


def state_path(app_spec: str) -> Path:
    name = hashlib.blake2b(app_spec.encode(), digest_size=6).hexdigest()
    return state_dir() / f"{name}.json"


def write_state(info: DaemonInfo) -> None:
    state_path(info.app_spec).write_text(info.model_dump_json())


def _app_file(app_spec: str) -> Path:
    """The file a spec points at, mirroring load_app's resolution."""
    if ":" in app_spec:
        module_name = app_spec.rpartition(":")[0]
        candidate = Path(*module_name.split(".")).with_suffix(".py")
        if not candidate.is_file():
            module = importlib.import_module(module_name)
            if module.__file__ is None:
                raise RuntimeError(f"cannot locate the source of {app_spec}")
            return Path(module.__file__).resolve()
        return candidate.resolve()
    path = Path(app_spec)
    if path.suffix != ".py":
        path = path.with_suffix(".py")
    if not path.is_file():
        raise RuntimeError(f"cannot locate the source of {app_spec}: {path}")
    return path.resolve()


def source_fingerprint(app_spec: str) -> str:
    """Plain stat text for the app file and every .py under its directory.

    Compared only for equality; no hashing needed, and stat-only is cheap
    enough to run before every command.
    """
    root = _app_file(app_spec).parent
    lines = sorted(
        f"{p.relative_to(root)} {p.stat().st_mtime_ns} {p.stat().st_size}"
        for p in root.rglob("*.py")
    )
    return "\n".join(lines)
