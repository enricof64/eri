# SPDX-License-Identifier: AGPL-3.0-only
"""Agent crews (SPEC §854): a lead and up to five slots, run as consult sub-turns in one background job.

Off unless `CREWS` is on: every route answers 404 `crews.off`, nothing is created on disk."""
import os


def enabled() -> bool:
    """Read at call time (a test or an operator flips it without a restart)."""
    return os.getenv("CREWS", "").strip().lower() in ("1", "true", "yes", "on")
