"""SPEC §220: /v1/me/onboarding (state + first-run detection), and the review
rules for a fact imported from another assistant's pasted export."""
import json

import pytest

from conftest import CALLERS, FAKE_DB, srv
from mem0api import provenance as prov


@pytest.fixture
def store():
    rows = {}
    counts = {"n": 0, "fail": False}   # n = live memories the person has

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT value FROM brain_settings WHERE key=%s"):
            return [(rows[params[0]],)] if params[0] in rows else []
        if s.startswith("SELECT EXISTS(SELECT 1 FROM mem0_memories"):
            if counts["fail"]:
                raise RuntimeError("db down")
            return [(counts["n"] > 0,)]
        if s.startswith("INSERT INTO brain_settings") and params and params[0].startswith("onboarding:"):
            rows[params[0]] = json.loads(params[1])
            return []
        return None

    FAKE_DB.handler = handler
    yield rows, counts
    FAKE_DB.handler = None


def test_empty_brain_is_first_run(client, store):
    r = client.get("/v1/me/onboarding", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200
    d = r.json()
    assert d["first_run"] is True and d["known"] is True and d["status"] == "new"


def test_a_person_with_memories_is_not_first_run(client, store):
    store[1]["n"] = 3
    d = client.get("/v1/me/onboarding", headers=CALLERS["oidc-bob"]).json()
    assert d["first_run"] is False and d["known"] is True


def test_unreadable_count_never_claims_an_empty_brain(client, store):
    store[1]["fail"] = True
    d = client.get("/v1/me/onboarding", headers=CALLERS["oidc-bob"]).json()
    assert d["first_run"] is False and d["known"] is False


def test_put_stores_status_per_person_key(client, store):
    r = client.put("/v1/me/onboarding", json={"status": "done"}, headers=CALLERS["oidc-bob"])
    assert r.status_code == 200, r.text
    assert set(store[0]) == {"onboarding:bob"} and store[0]["onboarding:bob"]["status"] == "done"
    assert client.get("/v1/me/onboarding", headers=CALLERS["oidc-bob"]).json()["status"] == "done"
    assert client.get("/v1/me/onboarding", headers=CALLERS["oidc-alice"]).json()["status"] == "new"


def test_put_rejects_an_unknown_status(client, store):
    r = client.put("/v1/me/onboarding", json={"status": "running"}, headers=CALLERS["oidc-bob"])
    assert r.status_code == 422 and not store[0]


# ── review rules for a pasted import ────────────────────────────────────────

def _imp(**kw):
    return {"memory": "x", "metadata": {"provenance": {"kind": "imported", "via": "export-prompt", **kw}}}


def test_pasted_import_waits_for_review_until_confirmed():
    assert prov.of(_imp())["needs_review"] is True
    done = _imp()
    done["metadata"]["confirmed_at"] = "2026-11-15T10:00:00+00:00"
    assert prov.of(done)["needs_review"] is False
    assert prov.weight(prov.of(_imp())) < 1.0 < prov.weight(prov.of(done))


def test_older_imports_do_not_flood_the_queue():
    hermes = {"memory": "x", "metadata": {"provenance": {"kind": "imported", "channel": "hermes"}}}
    assert prov.of(hermes)["needs_review"] is False


def test_review_sql_selects_pasted_imports():
    from mem0api import memory_review as mr
    assert "export-prompt" in mr._REVIEW_SQL


def test_outdated_retires_without_deleting(client):
    srv.memory.seed("m1", "alice", "Lavorava a Torino")
    srv.memory.store["m1"]["metadata"] = {"tags": ["onboarding"]}
    FAKE_DB.executed.clear()
    r = client.post("/v1/memories/m1/outdated", headers=CALLERS["oidc-alice"])
    assert r.status_code == 200, r.text
    ups = [(s, p) for s, p in FAKE_DB.executed if "UPDATE mem0_memories SET payload = payload ||" in s]
    sql, params = ups[-1]
    # the tag is appended to what the row already has: nothing is overwritten
    assert "jsonb_build_object('tags', COALESCE(payload->'tags','[]'::jsonb) ||" in sql
    assert json.loads(params[1]) == ["superseded"] and json.loads(params[0])["outdated_at"]
    assert "DELETE" not in sql and "m1" in srv.memory.store          # nothing deleted


def test_outdated_needs_write_on_the_owner(client):
    srv.memory.seed("a1", "alice", "fatto di alice")
    srv.memory.store["a1"]["metadata"] = {}
    FAKE_DB.executed.clear()
    assert client.post("/v1/memories/a1/outdated", headers=CALLERS["oidc-bob"]).status_code in (403, 404)
    assert not [1 for s, _ in FAKE_DB.executed if "UPDATE mem0_memories" in s]
