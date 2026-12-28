# SPDX-License-Identifier: MPL-2.0
"""The mail filter: ONE verdict pipeline, a per-mailbox policy, a notification gate, an opt-in sort, shadow counters.
See `runtime.py` (what runs when), `verdict.py` (the pipeline), `policy.py` (the choices) and docs/brain-assist/mail-filter.md."""
from __future__ import annotations

from .runtime import enabled, sort_released  # noqa: F401
