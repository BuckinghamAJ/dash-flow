"""Make the project root importable so tests can load `examples.app`."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
