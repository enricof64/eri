# SPDX-License-Identifier: MPL-2.0
"""A failed AFFiNE workspace discovery must not delete the other workspaces' documents."""
from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packages"))

from ingest_core import config  # noqa: E402
from ingest_core.sources import affine  # noqa: E402


class _Resp:
    def raise_for_status(self):
        pass

    def json(self):
        return {"data": {"workspace": {"docs": {"edges": [
            {"node": {"id": "d-a", "title": "A", "updatedAt": "1"}}]}}}}


class _Client:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, *a, **k):
        return _Resp()


def _run(monkeypatch, discovered):
    deleted = []

    async def known(_src):
        return {"affine:d-a": {"alice": 1}, "affine:d-other-ws": {"alice": 1}}

    async def disc():
        return ["wsA"], discovered

    async def delete(doc_id, src, kn):
        deleted.append(doc_id)
        return 1

    async def mcp(*a, **k):
        return {"result": {"content": [{"type": "text", "text": "x" * 500}]}}

    async def nop(*a, **k):
        return True

    monkeypatch.setattr(config, "AFFINE_TOKEN", "t", raising=False)
    monkeypatch.setattr(config, "AFFINE_WS", "wsA", raising=False)
    monkeypatch.setattr(config, "AFFINE_URL", "http://affine", raising=False)
    monkeypatch.setattr(affine, "httpx", types.SimpleNamespace(AsyncClient=_Client))
    monkeypatch.setattr(affine, "rag_fetch_known", known)
    monkeypatch.setattr(affine, "_discover_workspaces", disc)
    monkeypatch.setattr(affine, "rag_delete_known_owners", delete)
    monkeypatch.setattr(affine, "affine_mcp_call", mcp)
    monkeypatch.setattr(affine, "rag_ingest", nop)
    monkeypatch.setattr(affine, "enqueue_weekly_distill", nop)
    monkeypatch.setattr(affine, "evict_if_owner_changed", nop)
    monkeypatch.setattr(affine, "write_markdown", lambda *a, **k: None)
    monkeypatch.setattr(affine, "delete_markdown", lambda *a, **k: None)
    monkeypatch.setattr(affine, "md_exists", lambda *a, **k: False)
    monkeypatch.setattr(affine, "load_state", lambda: {})
    monkeypatch.setattr(affine, "save_state", lambda s: None)
    asyncio.run(affine.ingest_affine())
    return deleted


def test_failed_discovery_does_not_prune_other_workspaces(monkeypatch):
    assert _run(monkeypatch, discovered=False) == []


def test_complete_discovery_still_prunes_stale_documents(monkeypatch):
    assert _run(monkeypatch, discovered=True) == ["affine:d-other-ws"]


def test_workspace_id_is_optional(monkeypatch):
    """Only URL and token set: the connector runs and discovers the workspaces (it used to log
    'non configurato' and index nothing)."""
    seen = []

    async def disc():
        seen.append(1)
        return ["wsA"], True

    _run(monkeypatch, discovered=True)            # wires every double
    monkeypatch.setattr(config, "AFFINE_WS", "", raising=False)
    monkeypatch.setattr(affine, "_discover_workspaces", disc)
    asyncio.run(affine.ingest_affine())
    assert seen, "discovery never ran: the connector was skipped as not configured"


def test_mcp_url_without_a_configured_workspace(monkeypatch):
    monkeypatch.setattr(config, "AFFINE_URL", "http://affine/", raising=False)
    monkeypatch.setattr(config, "AFFINE_WS", "", raising=False)
    monkeypatch.setattr(affine, "AFFINE_MCP_URL", "", raising=False)
    assert affine._affine_mcp_url("wsB") == "http://affine/api/workspaces/wsB/mcp"
