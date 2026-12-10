"""How a command finds its daemon, and how the daemon spots source changes."""

from __future__ import annotations

import getpass
import hashlib
import importlib
import os
import sys
from pathlib import Path
from tempfile import gettempdir

from dash_flow.config import Config
from dash_flow.daemon.protocol import DaemonInfo
from dash_flow.errors import AppLoadError


def _user_tag() -> str:
    if sys.platform == "win32":
        return getpass.getuser()
    return str(os.getuid())


def state_dir() -> Path:
    """$XDG_RUNTIME_DIR/dash-flow if set, else <tempdir>/dash-flow-<user>."""
    runtime = Config.load().xdg_runtime_dir
    base = (
        runtime / "dash-flow"
        if runtime is not None
        else Path(gettempdir()) / f"dash-flow-{_user_tag()}"
    )
    base.mkdir(parents=True, exist_ok=True)
    return base


def state_path(app_spec: str) -> Path:
    name = hashlib.blake2b(app_spec.encode(), digest_size=6).hexdigest()
    return state_dir() / f"{name}.json"


def log_path(app_spec: str) -> Path:
    """Stderr log file for a daemon process, alongside its state file."""
    return state_path(app_spec).with_suffix(".log")


def write_state(info: DaemonInfo) -> None:
    path = state_path(info.app_spec)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(info.model_dump_json())
    tmp.replace(path)


def app_file(app_spec: str) -> Path:
    """The file a spec points at, mirroring load_app's resolution."""
    if ":" in app_spec:
        module_name = app_spec.rpartition(":")[0]
        candidate = Path(*module_name.split(".")).with_suffix(".py")
        if not candidate.is_file():
            module = importlib.import_module(module_name)
            if module.__file__ is None:
                raise AppLoadError(f"cannot locate the source of {app_spec}")
            return Path(module.__file__).resolve()
        return candidate.resolve()
    path = Path(app_spec)
    if path.suffix != ".py":
        path = path.with_suffix(".py")
    if not path.is_file():
        raise AppLoadError(f"cannot locate the source of {app_spec}: {path}")
    return path.resolve()


def source_fingerprint(app_spec: str) -> str:
    """Plain stat text for the app file and every .py under its directory.

    Compared only for equality; no hashing needed, and stat-only is cheap
    enough to run before every command.
    """
    root = app_file(app_spec).parent
    lines = sorted(
        f"{p.relative_to(root)} {p.stat().st_mtime_ns} {p.stat().st_size}"
        for p in root.rglob("*.py")
    )
    return "\n".join(lines)
