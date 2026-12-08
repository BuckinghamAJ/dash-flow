"""Make the project root importable so tests can load `examples.app`."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

pytest_plugins = ["dash_interaction_json.testing.plugin"]


@pytest.fixture(autouse=True)
def _isolated_daemon_state(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep daemon state files out of the real runtime dir during tests."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path_factory.mktemp("dij-runtime")))
