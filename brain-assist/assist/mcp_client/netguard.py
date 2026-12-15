# SPDX-License-Identifier: MPL-2.0
"""SSRF guard: the implementation moved to `brain_core.netguard` (SPEC §784.2e) so that
eri-brain-api, eri-brain-ingest and the DAV helpers share it. This module stays the import path
brain-assist code and tests already use, and IS the shared module (same object), so
`monkeypatch.setattr(netguard, "RESOLVER", ...)` keeps working."""
import sys

from brain_core import netguard as _shared

sys.modules[__name__] = _shared
