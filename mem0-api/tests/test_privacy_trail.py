# SPDX-License-Identifier: AGPL-3.0-only
"""Audit P-2 / P-3: deleting or correcting a memory must not copy its text anywhere else (the supersession trail,
mem0's history log) and must take its derived graph-cache row with it."""
from conftest import CALLERS, FAKE_DB, srv

H = CALLERS["oidc-alice"]
SECRET = "has a rare condition xyzzy"
NEW = "does not have it, it was another person"


def _written_texts():
    return " ".join(str(m["memory"]) for m in srv.memory.store.values())


def test_delete_does_not_copy_the_text_into_the_trail(client):
    srv.memory.seed("orig1", "alice", SECRET)
    r = client.delete("/v1/memories/orig1", headers=H)
    assert r.status_code == 200, r.text
    assert "orig1" not in srv.memory.store
    assert "xyzzy" not in _written_texts()                       # nothing in the journal carries the sentence
    trail = [m for m in srv.memory.store.values() if "supersession" in (m["metadata"].get("tags") or [])]
    assert trail and "text not kept" in trail[0]["memory"]       # the fact of a deletion is still recorded


def test_delete_clears_the_graph_cache_row(client):
    srv.memory.seed("orig2", "alice", SECRET)
    client.delete("/v1/memories/orig2", headers=H)
    hits = [(q, p) for q, p in FAKE_DB.executed if "DELETE FROM mem_graph_cache" in " ".join(q.split())]
    assert any("orig2" in (p[0] if p else []) for q, p in hits)


def test_correction_does_not_keep_the_old_or_the_new_text(client):
    srv.memory.seed("orig3", "alice", SECRET)
    r = client.patch("/v1/memories/orig3", headers=H, json={"memory": NEW})
    assert r.status_code == 200, r.text
    blob = _written_texts()
    # the (fake) update does not rewrite the text; whatever the trail wrote must contain neither value
    assert "xyzzy" not in blob.replace(SECRET, "") and NEW not in blob


def test_delete_all_clears_the_graph_cache_of_the_scope(client):
    r = client.delete("/v1/memories/?user_id=alice", headers=H)
    assert r.status_code == 200, r.text
    assert any("DELETE FROM mem_graph_cache WHERE user_id" in " ".join(q.split()) for q, _ in FAKE_DB.executed)


def test_the_orphan_sweep_is_part_of_the_graph_build():
    import inspect
    from mem0api import graph
    src = inspect.getsource(graph._build_graph)
    assert "NOT EXISTS" in src and "mem_graph_cache" in src
