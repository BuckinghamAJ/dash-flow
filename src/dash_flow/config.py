"""Centralized environment and pyproject.toml configuration boundary."""

from __future__ import annotations

import os
import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Annotated, NamedTuple, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dash_flow.errors import ConfigError

type ConfigData = dict[str, object]
type FileKey = tuple[str, int, int, int, int]

_ENV_SPECS: tuple[tuple[str, str], ...] = (
    ("app", "DASH_FLOW_APP"),
    ("url", "DASH_FLOW_URL"),
    ("max_cascade_steps", "DASH_FLOW_MAX_CASCADE_STEPS"),
    ("http_timeout", "DASH_FLOW_HTTP_TIMEOUT"),
    ("daemon_startup_timeout", "DASH_FLOW_DAEMON_STARTUP_TIMEOUT"),
    ("daemon_call_timeout", "DASH_FLOW_DAEMON_CALL_TIMEOUT"),
    ("quiet", "DASH_FLOW_QUIET"),
    ("health_strict", "DASH_FLOW_HEALTH_STRICT"),
    ("compact", "DASH_FLOW_COMPACT"),
    ("xdg_runtime_dir", "XDG_RUNTIME_DIR"),
)


class _EnvEntry(NamedTuple):
    key: str
    value: str | None


class Config(BaseModel):
    """Validated runtime configuration from env vars and `[tool.dash-flow]`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    app: str | None = None
    url: str | None = None
    max_cascade_steps: Annotated[int, Field(ge=1)] = 50
    http_timeout: Annotated[float, Field(gt=0)] = 30.0
    daemon_startup_timeout: Annotated[float, Field(gt=0)] = 15.0
    daemon_call_timeout: Annotated[float, Field(gt=0)] = 300.0
    quiet: bool = False
    health_strict: bool = False
    compact: bool = False
    xdg_runtime_dir: Path | None = None

    @classmethod
    def load(cls, *, cwd: Path | None = None) -> Config:
        """Load configuration with precedence: env vars > pyproject.toml > defaults."""
        pyproject = _find_pyproject((cwd or Path.cwd()).resolve())
        file_key: FileKey | None = None
        if pyproject is not None:
            try:
                st = pyproject.stat()
            except OSError as error:
                raise ConfigError(f"failed to read {pyproject}: {error}") from error
            file_key = (str(pyproject), st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
        env_snapshot = tuple(_EnvEntry(key, os.environ.get(env_var)) for key, env_var in _ENV_SPECS)
        return _load_cached(file_key, env_snapshot)

    @classmethod
    def from_env(cls) -> Config:
        """Alias for `Config.load()`."""
        return cls.load()


@lru_cache(maxsize=32)
def _load_cached(file_key: FileKey | None, env_snapshot: tuple[_EnvEntry, ...]) -> Config:
    merged = _read_pyproject_section(Path(file_key[0])) if file_key is not None else {}
    if "xdg_runtime_dir" in merged:
        raise ConfigError("xdg_runtime_dir can only be set via XDG_RUNTIME_DIR")
    for entry in env_snapshot:
        if entry.value:
            merged[entry.key] = Path(entry.value) if entry.key == "xdg_runtime_dir" else entry.value
    try:
        return Config.model_validate(merged)
    except ValidationError as error:
        raise ConfigError(f"invalid dash-flow configuration: {error}") from error


def _find_pyproject(start: Path) -> Path | None:
    current = start.resolve()
    for directory in (current, *current.parents):
        candidate = directory / "pyproject.toml"
        if candidate.is_file():
            return candidate
    return None


def _read_pyproject_section(path: Path) -> ConfigData:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"failed to read {path}: {error}") from error
    tool = raw.get("tool")
    if not isinstance(tool, dict) or "dash-flow" not in tool:
        return {}
    section = tool["dash-flow"]
    if not isinstance(section, dict):
        raise ConfigError(f"[tool.dash-flow] in {path} must be a table")
    return dict(cast("ConfigData", section))
