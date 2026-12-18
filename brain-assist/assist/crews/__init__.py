# SPDX-License-Identifier: MPL-2.0
"""Agent crews (SPEC §854): a lead and up to five slots, run as consult sub-turns in one background job.

Off unless `CREWS` is on: every route answers 404 `crews.off`, nothing is created on disk."""
import os
from .. import instance as _inst


def enabled() -> bool:
    """Read at call time (a test or an operator flips it without a restart)."""
    return _inst.getenv("CREWS", "").strip().lower() in ("1", "true", "yes", "on")
