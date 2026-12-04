"""Allow `python -m dash_interaction_json.daemon`."""

import sys

from .server import main

sys.exit(main())
