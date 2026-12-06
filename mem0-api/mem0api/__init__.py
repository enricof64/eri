# SPDX-License-Identifier: AGPL-3.0-only
"""mem0-api, split by area. `server.py` builds the app from these modules.

The package import comes first everywhere, so this is where brain_core
(packages/) becomes importable inside the image, as server.py did before.
"""
import os
import sys

# The mem0 library sends anonymous usage statistics (PostHog) unless this is
# off, and it reads the variable when it is first imported. ERI keeps the data
# on the owner's server, so it is switched off here, before anything imports
# mem0. An operator who really wants it can set MEM0_TELEMETRY=True.
os.environ.setdefault("MEM0_TELEMETRY", "False")

sys.path.insert(0, "/app/packages")
