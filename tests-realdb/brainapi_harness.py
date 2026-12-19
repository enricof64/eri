# SPDX-License-Identifier: MPL-2.0
"""eri-brain-api's real `server.py` on a real, migrated Postgres.

The unit suite of eri-brain-api (tests/conftest.py) swaps `psycopg2` for a double in
`sys.modules`, so a statement like the DELETE of `_revoke_access_of` is never run there.
This process has the real driver: the only thing replaced is `mem0` (its model stack is
not needed by the routes under test and would load embedding models).
"""
from __future__ import annotations

import importlib.util
import os
import sys
import types

from conftest import ROOT

API = ROOT / "eri-brain-api"
ADMIN_TOKEN = "realdb-admin-token"  # gitleaks:allow


class _Memory:
    def __init__(self):
        self.llm = types.SimpleNamespace(client=types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=lambda **kw: None))))
        self.embedding_model = types.SimpleNamespace(embed=lambda t: [0.0])

    @classmethod
    def from_config(cls, config):
        return cls()


def _stub_mem0():
    if "mem0" in sys.modules and getattr(sys.modules["mem0"], "__file__", None):
        return
    mem0 = types.ModuleType("mem0")
    mem0.Memory = _Memory
    llms = types.ModuleType("mem0.llms")
    openai = types.ModuleType("mem0.llms.openai")
    openai.OpenAILLM = type("OpenAILLM", (), {"_parse_response": lambda *a, **k: None})
    sys.modules.update({"mem0": mem0, "mem0.llms": llms, "mem0.llms.openai": openai})


def load_api():
    """Import eri-brain-api/server.py once, for real."""
    if "_brain_api_realdb" in sys.modules:
        return sys.modules["_brain_api_realdb"]
    os.environ.update({
        "DAV_DISCOVERY": "off", "OUTBOUND_GUARD_MODE": "off", "INSIGHTS_ENABLED": "0",
        "BRAIN_WARMUP": "0", "GOOGLE_SYNC": "0", "BRAIN_ADMIN_TOKEN": ADMIN_TOKEN,
        "BRAIN_DEFAULT_USER": "alice", "REST_AUTH_MODE": "enforce",
    })
    for p in (API, ROOT / "shared", ROOT / "packages"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    _stub_mem0()
    spec = importlib.util.spec_from_file_location("_brain_api_realdb", API / "server.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_brain_api_realdb"] = mod
    spec.loader.exec_module(mod)
    return mod
