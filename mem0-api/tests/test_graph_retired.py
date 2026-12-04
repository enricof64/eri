# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC 728: the graph ignores superseded/archived memories and drops their extraction cache."""
from conftest import CALLERS, FAKE_DB

H = CALLERS["admin-token"]


def test_graph_excludes_retired_memories_and_cleans_cache(client):
    seen = []
    FAKE_DB.handler = lambda sql, params: (seen.append(" ".join(sql.split())) or None)
    client.get("/v1/graph/?user_id=alice", headers=H)
    q = [s for s in seen if "FROM mem0_memories WHERE payload->>'user_id'" in s]
    assert q and all("'superseded','archived'" in s for s in q)
    seen.clear()
    client.post("/v1/graph/rebuild?user_id=alice", headers=H)
    sel = [s for s in seen if s.startswith("SELECT id, payload FROM mem0_memories")]
    assert sel and all("'superseded','archived'" in s for s in sel)
    dele = [s for s in seen if s.startswith("DELETE FROM mem_graph_cache")]
    retired = [s for s in dele if "memory_id IN (SELECT id::text FROM mem0_memories" in s]
    assert len(retired) == 1
    assert any("NOT EXISTS" in s for s in dele)      # and the rows of memories that no longer exist at all (audit P-3)
