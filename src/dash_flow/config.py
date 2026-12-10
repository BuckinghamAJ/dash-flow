"""Centralized environment and pyproject.toml configuration boundary."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Annotated, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dash_flow.errors import ConfigError

type ConfigData = dict[str, object]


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
        merged = _load_pyproject_section(cwd or Path.cwd())
        if "xdg_runtime_dir" in merged:
            raise ConfigError("xdg_runtime_dir can only be set via XDG_RUNTIME_DIR")
        merged.update(_read_env_overrides())
        try:
            return cls.model_validate(merged)
        except ValidationError as error:
            raise ConfigError(f"invalid dash-flow configuration: {error}") from error

    @classmethod
    def from_env(cls) -> Config:
        """Alias for `Config.load()`."""
        return cls.load()


def _find_pyproject(start: Path) -> Path | None:
    current = start.resolve()
    for directory in (current, *current.parents):
        candidate = directory / "pyproject.toml"
        if candidate.is_file():
            return candidate
    return None


def _load_pyproject_section(cwd: Path) -> ConfigData:
    path = _find_pyproject(cwd)
    if path is None:
        return {}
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


def _read_env_overrides() -> ConfigData:
    overrides: ConfigData = {}
    _set_str(overrides, "app", "DASH_FLOW_APP")
    _set_str(overrides, "url", "DASH_FLOW_URL")
    _set_str(overrides, "max_cascade_steps", "DASH_FLOW_MAX_CASCADE_STEPS")
    _set_str(overrides, "http_timeout", "DASH_FLOW_HTTP_TIMEOUT")
    _set_str(overrides, "daemon_startup_timeout", "DASH_FLOW_DAEMON_STARTUP_TIMEOUT")
    _set_str(overrides, "daemon_call_timeout", "DASH_FLOW_DAEMON_CALL_TIMEOUT")
    _set_str(overrides, "quiet", "DASH_FLOW_QUIET")
    _set_str(overrides, "health_strict", "DASH_FLOW_HEALTH_STRICT")
    _set_str(overrides, "compact", "DASH_FLOW_COMPACT")
    if raw_runtime := os.environ.get("XDG_RUNTIME_DIR"):
        overrides["xdg_runtime_dir"] = Path(raw_runtime)
    return overrides


def _set_str(target: ConfigData, key: str, env_var: str) -> None:
    value = os.environ.get(env_var)
    if value:
        target[key] = value
