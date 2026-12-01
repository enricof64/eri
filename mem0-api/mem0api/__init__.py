# SPDX-License-Identifier: AGPL-3.0-only
"""mem0-api, split by area. `server.py` builds the app from these modules.

The package import comes first everywhere, so this is where brain_core
(packages/) becomes importable inside the image, as server.py did before.
"""
import sys

sys.path.insert(0, "/app/packages")
