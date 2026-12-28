# SPDX-License-Identifier: MPL-2.0
"""Entry point: `docker exec <eri-brain-ingest> python relink_seed.py preflight|seed|revert|prune-old ...` (see ingest_core/relink_seed.py)."""
from ingest_core.relink_seed import main

if __name__ == "__main__":
    raise SystemExit(main())
