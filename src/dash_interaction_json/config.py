"""Centralized environment configuration boundary."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict


class Config(BaseModel):
    """Validated runtime configuration loaded from environment variables."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    url: str | None = None
    xdg_runtime_dir: Path | None = None

    @classmethod
    def from_env(cls) -> Config:
        raw_url = os.environ.get("DIJ_URL") or None
        raw_runtime = os.environ.get("XDG_RUNTIME_DIR") or None
        return cls(
            url=raw_url,
            xdg_runtime_dir=Path(raw_runtime) if raw_runtime else None,
        )
