"""Centralized environment and pyproject.toml configuration boundary."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Annotated, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dash_flow.errors import ConfigError

type ConfigData = dict[str, object]

DEFAULT_MAX_CASCADE_STEPS = 50

_ENV_KEYS: tuple[tuple[str, str], ...] = (
    ("app", "DASH_FLOW_APP"),
    ("url", "DASH_FLOW_URL"),
    ("max_cascade_steps", "DASH_FLOW_MAX_CASCADE_STEPS"),
    ("xdg_runtime_dir", "XDG_RUNTIME_DIR"),
)


class Config(BaseModel):
    """Validated runtime configuration from env vars and `[tool.dash-flow]`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    app: str | None = None
    url: str | None = None
    max_cascade_steps: Annotated[int, Field(ge=1)] = DEFAULT_MAX_CASCADE_STEPS
    xdg_runtime_dir: Path | None = None

    @classmethod
    def load(cls, *, cwd: Path | None = None) -> Config:
        """Load configuration with precedence: env vars > pyproject.toml > defaults."""
        pyproject = _find_pyproject((cwd or Path.cwd()).resolve())
        merged = _read_pyproject_section(pyproject) if pyproject is not None else {}
        if "xdg_runtime_dir" in merged:
            raise ConfigError("xdg_runtime_dir can only be set via XDG_RUNTIME_DIR")
        for key, env_var in _ENV_KEYS:
            value = os.environ.get(env_var)
            if value:
                merged[key] = Path(value) if key == "xdg_runtime_dir" else value
        try:
            return cls.model_validate(merged)
        except ValidationError as error:
            raise ConfigError(f"invalid dash-flow configuration: {error}") from error


def _find_pyproject(start: Path) -> Path | None:
    for directory in (start, *start.parents):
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
