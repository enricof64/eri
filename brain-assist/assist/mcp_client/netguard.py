# SPDX-License-Identifier: AGPL-3.0-only
"""SSRF guard: the implementation moved to `brain_core.netguard` (SPEC §784.2e) so that
mem0-api, mem0-ingest and the DAV helpers share it. This module stays the import path
brain-assist code and tests already use, and IS the shared module (same object), so
`monkeypatch.setattr(netguard, "RESOLVER", ...)` keeps working."""
import sys

from brain_core import netguard as _shared

sys.modules[__name__] = _shared
