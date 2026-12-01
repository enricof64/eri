# SPDX-License-Identifier: AGPL-3.0-only
"""Building blocks of the ingest service (see ``ingest.py`` for the entry point)."""
import logging
import sys

# Shared libraries (brain_core) live outside the service directory; the
# Dockerfile copies them to /app/packages. This must run before any
# ``brain_core`` import in the submodules.
sys.path.insert(0, "/app/packages")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
