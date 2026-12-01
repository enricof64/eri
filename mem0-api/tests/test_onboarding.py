# SPDX-License-Identifier: AGPL-3.0-only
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
        if s.startswith("DELETE FROM brain_settings WHERE key=%s"):
            rows.pop(params[0], None)
            return []
        if s.startswith("INSERT INTO brain_settings") and params and params[0].startswith("onboarding-interview:"):
            assert "|| EXCLUDED.value" not in s                       # the state document is REPLACED
            rows[params[0]] = json.loads(params[1])
            return []
        if s.startswith("INSERT INTO brain_settings") and params and params[0].startswith("onboarding:"):
            # `value || EXCLUDED.value`: the patch is MERGED into the stored row
            assert "|| EXCLUDED.value" in s
            rows[params[0]] = {**rows.get(params[0], {}), **json.loads(params[1])}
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
    r = client.put("/v1/me/onboarding", json={"status": "bogus"}, headers=CALLERS["oidc-bob"])
    assert r.status_code == 422 and not store[0]
    assert client.put("/v1/me/onboarding", json={}, headers=CALLERS["oidc-bob"]).status_code == 422


def test_interview_summary_is_kept_when_the_card_is_dismissed(client, store):
    """SPEC §233: a dismissal must not erase a paused interview (and the summary holds no answers)."""
    iv = {"phase": "paused", "asked": 3, "total": 9, "block": 1}
    r = client.put("/v1/me/onboarding", json={"status": "paused", "interview": iv}, headers=CALLERS["oidc-bob"])
    assert r.status_code == 200 and r.json()["interview"] == iv
    client.put("/v1/me/onboarding", json={"status": "dismissed"}, headers=CALLERS["oidc-bob"])
    d = client.get("/v1/me/onboarding", headers=CALLERS["oidc-bob"]).json()
    assert d["status"] == "dismissed" and d["interview"] == iv


def test_interview_summary_is_closed(client, store):
    bad = [{"phase": "paused", "asked": 3, "total": 9, "answer": "x"},       # extra key is ignored, not stored
           {"phase": "weird", "asked": 1, "total": 2}, {"phase": "asking", "asked": -1, "total": 2},
           {"phase": "asking", "asked": 1, "total": 5000}]
    r = client.put("/v1/me/onboarding", json={"interview": bad[0]}, headers=CALLERS["oidc-bob"])
    assert r.status_code == 200 and "answer" not in json.dumps(store[0])
    for b in bad[1:]:
        assert client.put("/v1/me/onboarding", json={"interview": b}, headers=CALLERS["oidc-bob"]).status_code == 422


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
    assert "'via' = ANY(%s)" in mr._REVIEW_SQL
    assert set(prov.REVIEW_VIA) == {"export-prompt", "onboarding-interview", "chat-export"}


@pytest.mark.parametrize("via,kind", [("onboarding-interview", "stated"), ("onboarding-interview", "derived"),
                                      ("chat-export", "imported"), ("export-prompt", "imported")])
def test_interview_and_chat_export_facts_wait_for_review(via, kind):
    m = {"memory": "x", "metadata": {"provenance": {"kind": kind, "via": via}}}
    assert prov.of(m)["needs_review"] is True
    assert prov.weight(prov.of(m)) == 0.9
    m["metadata"]["confirmed_at"] = "2026-11-16T10:00:00+00:00"
    assert prov.of(m)["needs_review"] is False and prov.weight(prov.of(m)) > 1.0


def test_a_plain_stated_fact_is_not_queued():
    m = {"memory": "x", "metadata": {"provenance": {"kind": "stated", "via": "remember"}}}
    assert prov.of(m)["needs_review"] is False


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


# ── the interview's working state: a service-only route (SPEC §233) ─────────

BODY = {"state": {"version": 1, "pending": [{"text": "planted"}]}, "status": "running",
        "interview": {"phase": "asking", "asked": 1, "total": 9, "block": 0}}
URL = "/v1/internal/onboarding/interview?user_id=bob"


def test_a_persons_own_credentials_cannot_read_write_or_delete_interview_state(client, store):
    for who in ("oidc-bob", "bob-token", "personal-all", "no-token"):
        h = CALLERS[who]
        assert client.put(URL, json=BODY, headers=h).status_code in (401, 403), who
        assert client.get(URL, headers=h).status_code in (401, 403), who
        assert client.delete(URL, headers=h).status_code in (401, 403), who
    assert not store[0]


def test_the_service_keeps_one_state_document_and_the_summary_with_it(client, store):
    h = CALLERS["service-all"]
    assert client.get(URL, headers=h).json() == {"state": None}
    r = client.put(URL, json=BODY, headers=h)
    assert r.status_code == 200, r.text
    assert store[0]["onboarding-interview:bob"] == BODY["state"]
    assert store[0]["onboarding:bob"]["status"] == "running" and store[0]["onboarding:bob"]["interview"]["asked"] == 1
    assert "planted" not in json.dumps(store[0]["onboarding:bob"])        # the summary holds no content
    assert client.get(URL, headers=h).json()["state"] == BODY["state"]
    # a dashboard dismissal does not erase it, and the person's own read shows the summary
    client.put("/v1/me/onboarding", json={"status": "dismissed"}, headers=CALLERS["oidc-bob"])
    assert store[0]["onboarding:bob"]["interview"]["phase"] == "asking"


def test_state_is_capped_and_reset_goes_back_to_new(client, store):
    h = CALLERS["service-all"]
    big = {**BODY, "state": {"pending": ["x" * 70_000]}}
    assert client.put(URL, json=big, headers=h).status_code == 422 and "onboarding-interview:bob" not in store[0]
    assert client.put(URL.replace("bob", "Bad Name!"), json=BODY, headers=h).status_code == 422
    assert client.put("/v1/internal/onboarding/other?user_id=bob", json=BODY, headers=h).status_code == 404
    client.put(URL, json=BODY, headers=h)
    r = client.delete(URL, headers=h)
    assert r.status_code == 200 and "onboarding-interview:bob" not in store[0]
    assert store[0]["onboarding:bob"]["status"] == "new" and store[0]["onboarding:bob"]["interview"]["phase"] == "idle"
    assert client.put(URL, json={**BODY, "status": "weird"}, headers=h).status_code == 422


def test_an_interview_not_touched_for_two_weeks_is_no_longer_reported():
    from onboarding import shape
    old = {"status": "paused", "updated_at": "2026-01-01T00:00:00+00:00",
           "interview": {"phase": "paused", "asked": 3, "total": 9, "block": 1}}
    d = shape(old, None)
    assert d["status"] == "new" and "interview" not in d
    fresh = dict(old, updated_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat())
    assert shape(fresh, None)["status"] == "paused"
    assert shape(dict(old, status="done", interview={"phase": "done", "asked": 9, "total": 9, "block": 4}), None)["status"] == "done"


# ── the first-run flow (SPEC §351): own state, per-person isolation, no acting-as, admin reset ──

def put_flow(client, who, status, step=None):
    flow = {"status": status, **({"step": step} if step else {})}
    return client.put("/v1/me/onboarding", json={"flow": flow}, headers=CALLERS[who])


@pytest.fixture
def flow_store(store):
    """`store` plus the admin reset's two statements: the user lookup and the removal of `flow` from the row."""
    rows, _ = store
    inner = FAKE_DB.handler

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT 1 FROM brain_users WHERE user_id=%s"):
            return [(1,)] if params[0] in ("bob", "alice") else []
        if s.startswith("UPDATE brain_settings SET value = COALESCE(value, '{}'::jsonb) - 'flow'"):
            if params[0] in rows:
                rows[params[0]] = {k: v for k, v in rows[params[0]].items() if k != "flow"}
            return []
        return inner(sql, params)

    FAKE_DB.handler = handler
    yield rows


def test_a_person_with_no_flow_is_new(client, store):
    assert client.get("/v1/me/onboarding", headers=CALLERS["oidc-bob"]).json()["flow"] == {"status": "new"}


def test_flow_step_is_kept_so_the_flow_resumes(client, store):
    r = put_flow(client, "oidc-bob", "running", "memories")
    assert r.status_code == 200 and r.json()["flow"] == {"status": "running", "step": "memories"}
    assert client.get("/v1/me/onboarding", headers=CALLERS["oidc-bob"]).json()["flow"]["step"] == "memories"
    assert client.get("/v1/me/onboarding", headers=CALLERS["oidc-alice"]).json()["flow"] == {"status": "new"}


def test_flow_is_closed_and_hides_its_step_once_finished(client, store):
    assert put_flow(client, "oidc-bob", "running", "bogus").status_code == 422
    assert put_flow(client, "oidc-bob", "paused").status_code == 422
    d = put_flow(client, "oidc-bob", "done", "connect").json()
    assert d["flow"] == {"status": "done"}


def test_the_interview_finishing_does_not_finish_the_flow(client, store):
    """brain-assist writes status=done when «Conosciamoci» ends: the person must still reach the import step."""
    put_flow(client, "oidc-bob", "running", "intro")
    client.put("/v1/me/onboarding", json={"status": "done"}, headers=CALLERS["oidc-bob"])
    d = client.get("/v1/me/onboarding", headers=CALLERS["oidc-bob"]).json()
    assert d["status"] == "done" and d["flow"] == {"status": "running", "step": "intro"}


def test_the_welcome_card_dismissal_does_not_skip_the_flow(client, store):
    client.put("/v1/me/onboarding", json={"status": "dismissed"}, headers=CALLERS["oidc-bob"])
    assert client.get("/v1/me/onboarding", headers=CALLERS["oidc-bob"]).json()["flow"] == {"status": "new"}


def test_two_people_do_not_share_the_flow(client, store):
    put_flow(client, "oidc-bob", "dismissed")
    assert client.get("/v1/me/onboarding", headers=CALLERS["oidc-alice"]).json()["flow"] == {"status": "new"}
    assert set(store[0]) == {"onboarding:bob"}


def test_flow_put_is_idempotent(client, store):
    for _ in range(3):
        d = put_flow(client, "oidc-bob", "done").json()
    assert d["flow"] == {"status": "done"} and list(store[0]) == ["onboarding:bob"]


def test_an_administrator_acting_as_a_person_cannot_write_their_onboarding():
    """«Configure as» (SPEC §321): the actor resolves to the person, with `impersonator` set. PUT is refused."""
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from onboarding import make_router

    app = FastAPI()
    acts = {"acting": SimpleNamespace(user_id="bob", impersonator="owner"), "plain": SimpleNamespace(user_id="bob", impersonator="")}
    mode = {"who": "acting"}
    app.include_router(make_router(get_pg_conn=lambda: (_ for _ in ()).throw(AssertionError("no DB write expected")),
                                   any_actor=lambda: acts[mode["who"]]))
    c = TestClient(app)
    r = c.put("/v1/me/onboarding", json={"flow": {"status": "done"}})
    assert r.status_code == 403
    assert c.put("/v1/me/onboarding", json={"status": "dismissed"}).status_code == 403


def test_admin_reset_puts_a_person_back_to_new_and_keeps_the_interview(client, flow_store):
    iv = {"phase": "paused", "asked": 3, "total": 9, "block": 1}
    client.put("/v1/me/onboarding", json={"status": "paused", "interview": iv}, headers=CALLERS["oidc-bob"])
    put_flow(client, "oidc-bob", "done", "connect")
    r = client.post("/v1/users/bob/onboarding/reset", headers=CALLERS["admin-token"])
    assert r.status_code == 200 and r.json() == {"user_id": "bob", "flow": {"status": "new"}}
    d = client.get("/v1/me/onboarding", headers=CALLERS["oidc-bob"]).json()
    assert d["flow"] == {"status": "new"} and d["interview"] == iv
    assert client.post("/v1/users/bob/onboarding/reset", headers=CALLERS["admin-token"]).status_code == 200   # idempotent


def test_reset_touches_only_that_person(client, flow_store):
    put_flow(client, "oidc-alice", "done")
    client.post("/v1/users/bob/onboarding/reset", headers=CALLERS["admin-token"])
    assert client.get("/v1/me/onboarding", headers=CALLERS["oidc-alice"]).json()["flow"] == {"status": "done"}


def test_a_member_cannot_reset_anyone_not_even_themselves(client, flow_store):
    for who in ("oidc-bob", "bob-token"):
        assert client.post("/v1/users/alice/onboarding/reset", headers=CALLERS[who]).status_code == 403
        assert client.post("/v1/users/bob/onboarding/reset", headers=CALLERS[who]).status_code == 403
    assert client.post("/v1/users/alice/onboarding/reset", headers=CALLERS["no-token"]).status_code in (401, 403)


def test_reset_of_an_unknown_person_is_404_and_bad_ids_422(client, flow_store):
    assert client.post("/v1/users/nobody/onboarding/reset", headers=CALLERS["admin-token"]).status_code == 404
    assert client.post("/v1/users/Bad%20Id/onboarding/reset", headers=CALLERS["admin-token"]).status_code == 422
