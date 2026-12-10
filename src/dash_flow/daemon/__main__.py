"""Allow `python -m dash_flow.daemon`."""

import sys

from dash_flow.daemon.server import main

sys.exit(main())
