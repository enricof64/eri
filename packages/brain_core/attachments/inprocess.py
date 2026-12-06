# SPDX-License-Identifier: AGPL-3.0-only
"""TESTS AND DEVELOPMENT ONLY: the worker run inside the calling process, with none of the isolation.

Kept in its own module so that the gate image (which has no Pillow, pypdf or PyYAML on purpose) never imports the
extractors: `attachment_gate` does not import this file.
"""
from __future__ import annotations

from typing import Optional

from . import worker
from .policy import Limits


class InProcessRunner:
    def __init__(self, limits: Limits = Limits()):
        self.limits = limits

    def run(self, name: str, data: bytes, limits: Optional[Limits] = None) -> bytes:
        return worker.run_job(name, data, limits or self.limits)
