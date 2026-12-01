# SPDX-License-Identifier: AGPL-3.0-only
"""Memory proposals (migration 0021): a separate table, a human's «yes» is the only way into a memory. Fictional data only."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from conftest import CALLERS, FAKE_DB, srv

H = CALLERS["oidc-alice"]
NOW = datetime.now(timezone.utc)


def _row(pid="p1", user="alice", status="pending", subject="owner", ref=None, fact="Alice preferisce il te verde al caffe"):
    return (pid, user, fact, "preference", subject, ref, "asserted", "Mi piace di piu' il te verde", None, None, 0.9,
            "sensitive_category", "nextcloud", "Alice/Notes/a.md", "a.md", "hash1", "v6", None, status,
            NOW, NOW + timedelta(days=60), None, None, None)


def _handler(row):
    def h(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT id, user_id, fact") and "FROM memory_proposals" in s:
            return [row]
        return None
    return h


def test_create_is_an_idempotent_insert_for_the_callers_own_scope(client):
    FAKE_DB.executed.clear()
    FAKE_DB.handler = None
    body = {"user_id": "alice", "source": "nextcloud", "doc_id": "Alice/Notes/a.md", "title": "a.md", "content_hash": "h1",
            "distill_version": "v6", "proposals": [{"fact": "Alice preferisce il te verde", "category": "preference", "reason": "sensitive_category"}]}
    r = client.post("/v1/memory-proposals", json=body, headers=H)
    assert r.status_code == 200, r.text
    sql, params = [(s, p) for s, p in FAKE_DB.executed if "INSERT INTO memory_proposals" in s][-1]
    assert "ON CONFLICT (user_id, COALESCE(doc_id, ''), COALESCE(content_hash, ''), fact_hash) DO NOTHING" in sql
    assert params[0] == "alice" and params[-1] == srv.proposals.fact_hash("Alice preferisce il te verde")
    # nobody writes into another person's scope
    r = client.post("/v1/memory-proposals", json=body, headers=CALLERS["oidc-bob"])
    assert r.status_code in (403, 404)


def test_fact_hash_ignores_case_and_spacing():
    assert srv.proposals.fact_hash("Alice  ha UN  mutuo") == srv.proposals.fact_hash("alice ha un mutuo")


def test_list_marks_expired_first_and_returns_rows(client):
    FAKE_DB.executed.clear()
    FAKE_DB.handler = _handler(_row())
    r = client.get("/v1/memory-proposals?user_id=alice", headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["results"][0]["fact"].startswith("Alice preferisce")
    sqls = [" ".join(s.split()) for s, _ in FAKE_DB.executed]
    assert any("UPDATE memory_proposals SET status='expired'" in s and "expires_at < now()" in s for s in sqls)
    assert not any("DELETE" in s.upper() for s in sqls)
    FAKE_DB.handler = None


def test_the_count_route_is_not_read_as_an_id(client):
    FAKE_DB.handler = None
    assert client.get("/v1/memory-proposals/count?user_id=alice", headers=H).status_code == 200


def test_confirm_creates_a_confirmed_document_memory(client):
    FAKE_DB.executed.clear()
    FAKE_DB.handler = _handler(_row())
    srv.memory.calls.clear()
    r = client.post("/v1/memory-proposals/p1/confirm", headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "memory" and r.json()["memory_id"]
    assert ("add", "alice") in srv.memory.calls
    merge = [p for s, p in FAKE_DB.executed if "UPDATE mem0_memories SET payload = payload ||" in s][-1]
    patch = json.loads(merge[0])
    assert patch["confirmed_at"] and patch["provenance"]["via"] == "proposal" and patch["provenance"]["kind"] == "document"
    done = [(s, p) for s, p in FAKE_DB.executed if "UPDATE memory_proposals SET status=%s" in s][-1]
    assert done[1][0] == "confirmed"
    FAKE_DB.handler = None


def test_a_decided_proposal_cannot_be_confirmed_again(client):
    FAKE_DB.handler = _handler(_row(status="rejected"))
    assert client.post("/v1/memory-proposals/p1/confirm", headers=H).status_code == 409
    assert client.post("/v1/memory-proposals/p1/reject", headers=H).status_code == 409
    FAKE_DB.handler = None


def test_reject_closes_it_and_never_deletes(client):
    FAKE_DB.executed.clear()
    FAKE_DB.handler = _handler(_row())
    r = client.post("/v1/memory-proposals/p1/reject", headers=H)
    assert r.status_code == 200, r.text
    sqls = [" ".join(s.split()) for s, _ in FAKE_DB.executed]
    assert any("UPDATE memory_proposals SET status=%s" in s for s in sqls)
    assert not any("DELETE" in s.upper() for s in sqls)
    FAKE_DB.handler = None


def test_someone_else_cannot_decide_my_proposal(client):
    FAKE_DB.handler = _handler(_row())
    for path in ("confirm", "reject"):
        assert client.post(f"/v1/memory-proposals/p1/{path}", headers=CALLERS["oidc-bob"]).status_code in (403, 404)
    FAKE_DB.handler = None


def test_a_proposal_about_a_contact_never_becomes_a_memory(client):
    """subject=third confirms into the contact's CRM note; with no unique contact it stays pending (409), no memory is written."""
    FAKE_DB.handler = _handler(_row(subject="third", ref="Dario Esposto", fact="Dario Esposto lavora come geometra"))
    srv.memory.calls.clear()
    r = client.post("/v1/memory-proposals/p1/confirm", headers=H)
    assert r.status_code in (409, 502, 503, 500), r.text
    assert ("add", "alice") not in srv.memory.calls
    FAKE_DB.handler = None


def test_queue_groups_by_document_and_respects_the_daily_budget(client):
    rows = [_row(pid=f"p{i}", fact=f"Alice ha una preferenza di prova numero {i}") for i in range(3)]
    docs = [list(r) for r in rows]
    docs[0][13] = docs[1][13] = "Alice/Notes/a.md"          # doc_id: two facts of one document
    docs[2][13] = "Alice/Notes/b.md"

    def h(sql, params):
        s = " ".join(sql.split())
        if "count(DISTINCT" in s:
            return [(4,)]                                   # four documents already decided today
        if s.startswith("SELECT id, user_id, fact") and "status='pending'" in s:
            return [tuple(d) for d in docs]
        return None

    FAKE_DB.handler = h
    r = client.get("/v1/memory-proposals/queue?user_id=alice", headers=H)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["budget"] == {"daily": 5, "decided_today": 4, "remaining": 1}
    assert j["pending"] == {"documents": 2, "proposals": 3}
    assert len(j["documents"]) == 1 and len(j["documents"][0]["proposals"]) == 2     # the oldest document, whole
    r = client.get("/v1/memory-proposals/queue?user_id=alice&all=true", headers=H)
    assert len(r.json()["documents"]) == 2
    FAKE_DB.handler = None


def test_confirm_doc_needs_write_access_not_just_read(client):
    """A 'reader' grant (alice on the agent scope `helper`) lists the proposals but cannot promote them to memories."""
    FAKE_DB.executed.clear()
    FAKE_DB.handler = _handler(_row(user="helper"))
    srv.memory.calls.clear()
    tok = CALLERS["alice-token"]
    assert client.get("/v1/memory-proposals?user_id=helper", headers=tok).status_code == 200      # control: may read
    r = client.post("/v1/memory-proposals/confirm-doc", json={"user_id": "helper", "doc_id": "Alice/Notes/a.md"}, headers=tok)
    assert r.status_code == 403, r.text
    assert not srv.memory.calls and not any("SET status=%s, decided_at" in " ".join(s.split()) for s, _ in FAKE_DB.executed)
    FAKE_DB.handler = _handler(_row())                                                          # the owner still can
    ok = client.post("/v1/memory-proposals/confirm-doc", json={"user_id": "alice", "doc_id": "Alice/Notes/a.md"}, headers=H)
    assert ok.status_code == 200 and ok.json()["confirmed"] == 1
    FAKE_DB.handler = None
