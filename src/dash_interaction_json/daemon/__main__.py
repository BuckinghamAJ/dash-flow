"""Allow `python -m dash_interaction_json.daemon`."""

import sys

from dash_interaction_json.daemon.server import main

sys.exit(main())
