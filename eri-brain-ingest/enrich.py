# SPDX-License-Identifier: MPL-2.0
"""eri-brain-enrich, one-shot: `python enrich.py [tags|distill|all]` (see ingest_core/enrich.py).

Runs in the ingest image: started by the resident scheduler (INGEST_ENRICH_MODE=subprocess, the default) or by
a host cron (`external`). It exits when done, so whatever the LLM passes allocate goes back to the system."""
import sys

import ingest_core  # noqa: F401  (logging, /app/packages on the path)
from ingest_core.enrich import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
