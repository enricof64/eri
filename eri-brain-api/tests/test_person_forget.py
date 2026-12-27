# SPDX-License-Identifier: MPL-2.0
"""Forget ONE person for good: person-only, dry run by default, derived copies first and the eri-pim rows last, a failing layer keeps
the person, nothing with a name in the audit; and the trash window. Invented data."""
import pytest
from fastapi import HTTPException

from conftest import CALLERS, FAKE_DB
from brain_api import erase as E
from brain_api import person_forget as PF
from brain_api import pim_client as P
from brain_api import retention as RET

BOB = CALLERS["oidc-bob"]
ALICE = CALLERS["oidc-alice"]


@pytest.fixture
def world(monkeypatch):
    """eri-pim, the document index and brain-assist answer; every effect is recorded in order."""
    log = []
    state = {"refs": {"found": True, "kind": "external", "deleted": True, "legacy_ref": "src:crm:77"}}

    def pim(act, method, path, *, params=None, body=None):
        log.append(("pim", path, dict(body)))
        if path == "/v1/pim/admin/person-refs":
            return state["refs"]
        if path == "/v1/pim/admin/forget-person":
            return {"dry_run": body["dry_run"], "counts": {"people": 1, "notes": 4}, "removed": 5, "mirror": "written"}
        if path == "/v1/pim/admin/deleted-people":
            return {"people": state.get("trash", [])}
        raise AssertionError(path)

    def assist(base, path, headers, body, who):
        log.append(("assist", path, dict(body)))
        return {"counts": {"links": 1, "backup_files": 4} if not body.get("refresh_backup") else {}}

    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", "x" * 40)
    monkeypatch.setattr(P, "call_sync", pim)
    monkeypatch.setattr(PF, "_call", assist)
    monkeypatch.setattr(PF, "_assist_token", lambda: "tok")
    monkeypatch.setattr(PF, "_rag_chunks", lambda doc, src, user: log.append(("rag_count", doc, src)) or 3)
    monkeypatch.setattr(PF, "_rag_delete", lambda doc, src, user: log.append(("rag_delete", doc, src)) or 3)

    def handler(sql, params):
        s = " ".join(sql.split())
        if "people_summary" in s:
            log.append(("sql", s.split()[0], params))
            return [(1,)]
        return None
    FAKE_DB.handler = handler
    return log, state


def _audit():
    return [p for q, p in FAKE_DB.executed if "INSERT INTO brain_admin_audit" in " ".join(q.split())]


def test_a_dry_run_counts_every_layer_and_deletes_nothing(client, world):
    log, _ = world
    r = client.post("/v1/people/12/forget", headers=BOB, json={})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["mode"] == "dry_run" and b["status"] == "dry_run" and b["target"] == {"scope": "bob", "person_id": 12, "in_trash": True}
    assert set(b["layers"]) == {"rag_documents", "people_summary", "assist_stores", "pim_contacts"}
    assert b["layers"]["rag_documents"] == 6 and b["layers"]["pim_contacts"] == 5
    assert not [e for e in log if e[0] in ("rag_delete",) or (e[0] == "sql" and e[1] == "DELETE")]
    assert all(e[2].get("dry_run") is True for e in log if e[0] == "assist" or e[1] == "/v1/pim/admin/forget-person")
    assert b["not_removed"] and any("snapshots" in n for n in b["not_removed"])


def test_the_documents_are_found_by_the_new_id_and_by_the_old_one_from_the_legacy_reference(client, world):
    log, state = world
    client.post("/v1/people/12/forget", headers=BOB, json={})
    assert [(e[1], e[2]) for e in log if e[0] == "rag_count"] == [("pim:12", "pim"), ("monica:77", "monica")]
    log.clear()
    state["refs"] = {"found": True, "kind": "external", "deleted": False, "legacy_ref": None}      # born in eri-pim
    client.post("/v1/people/12/forget", headers=BOB, json={})
    assert [(e[1], e[2]) for e in log if e[0] == "rag_count"] == [("pim:12", "pim")]               # no old document is touched on a guess


def test_a_live_forget_empties_the_other_stores_first_and_the_pim_rows_last(client, world):
    log, _ = world
    r = client.post("/v1/people/12/forget", headers=BOB, json={"confirm": "12"})
    b = r.json()
    assert b["status"] == "erased" and b["failed"] == {} and b["mode"] == "live"
    order = [e[0] if e[0] != "pim" else e[1].rsplit("/", 1)[1] for e in log if e[0] in ("rag_delete", "sql", "assist", "pim")]
    assert order == ["person-refs", "rag_delete", "rag_delete", "sql", "assist", "forget-person", "assist"]
    assert log[-1][2].get("refresh_backup") is True                              # today's copy is written again, last
    assert [e[2]["dry_run"] for e in log if e[1:2] == ("/v1/pim/admin/forget-person",)] == [False]
    acts = [row[3] for row in _audit()]
    assert acts == ["person.forget.begin", "person.forget.done"]


def test_a_layer_that_fails_keeps_the_person_and_the_same_request_repeats(client, world, monkeypatch):
    log, _ = world
    monkeypatch.setattr(PF, "_rag_delete", lambda doc, src, user: (_ for _ in ()).throw(E.Unreachable("the document index unreachable (ConnectError)")))
    b = client.post("/v1/people/12/forget", headers=BOB, json={"confirm": "12"}).json()
    assert b["status"] == "partial" and "rag_documents" in b["failed"] and "pim_contacts" in b["failed"]
    assert not [e for e in log if e[1:2] == ("/v1/pim/admin/forget-person",)]    # eri-pim was not asked: the person is still there
    assert _audit()[-1][3] == "person.forget.partial"


def test_only_the_signed_in_person_for_their_own_contacts(client, world):
    log, _ = world
    for who in (CALLERS["service-all"], CALLERS["bob-token"], CALLERS["admin-token"], CALLERS["no-token"]):
        assert client.post("/v1/people/12/forget", headers=who, json={"confirm": "12"}).status_code in (401, 403), who
    r = client.post("/v1/people/12/forget", headers=BOB, json={"user_id": "alice", "confirm": "12"})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "forget.own_scope_only"
    r = client.post("/v1/people/12/forget", headers=BOB, json={"confirm": "13"})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "forget.confirm_mismatch"
    assert not [e for e in log if e[0] in ("rag_delete", "assist") or e[1:2] == ("/v1/pim/admin/forget-person",)]


def test_the_account_holder_a_stranger_and_an_install_without_eri_pim(client, world, monkeypatch):
    log, state = world
    state["refs"] = {"found": True, "kind": "self", "deleted": False, "legacy_ref": None}
    r = client.post("/v1/people/12/forget", headers=BOB, json={"confirm": "12"})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "forget.is_self"
    state["refs"] = {"found": False}
    assert client.post("/v1/people/12/forget", headers=BOB, json={"confirm": "12"}).status_code == 404
    monkeypatch.delenv("ERI_PIM_ACTOR_SECRET")
    r = client.post("/v1/people/12/forget", headers=BOB, json={})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "forget.pim_required"


def test_the_audit_carries_ids_and_counts_never_a_name(client, world):
    client.post("/v1/people/12/forget", headers=BOB, json={"confirm": "12"})
    text = repr(_audit())
    assert "bob:12" in text and "pim_contacts" in text
    assert "src:crm" not in text and "monica" not in text


# ── the trash window ─────────────────────────────────────────────────────────

def test_the_trash_rule_is_off_by_default_and_asks_nobody(world, monkeypatch):
    log, _ = world
    monkeypatch.delenv("PIM_TRASH_PURGE", raising=False)
    r = PF.purge_deleted_contacts("live")
    assert r["enabled"] is False and r["purged"] == 0 and not log
    monkeypatch.setenv("PIM_TRASH_PURGE", "on")
    monkeypatch.setenv("PIM_TRASH_RETENTION_DAYS", "0")             # 0 = keep for ever
    assert PF.purge_deleted_contacts("live")["enabled"] is False and not log


@pytest.mark.parametrize("raw,days", [("", 30), ("45", 45), ("0", 0), ("-3", 30), ("soon", 30), ("99999", 3650)])
def test_the_window_defaults_to_30_days(monkeypatch, raw, days):
    monkeypatch.setenv("PIM_TRASH_RETENTION_DAYS", raw)
    assert PF.trash_days() == days


def test_the_trash_rule_only_counts_until_the_mode_is_live_then_forgets_each_person(world, monkeypatch):
    log, state = world
    monkeypatch.setenv("PIM_TRASH_PURGE", "on")
    state["trash"] = [{"scope": "bob", "id": 12}, {"scope": "alice", "id": 5}]
    r = PF.purge_deleted_contacts("dry_run")
    assert (r["eligible"], r["purged"]) == (2, 0) and not [e for e in log if e[0] == "rag_delete"]
    assert log[0][2] == {"older_than_days": 30, "limit": 50}
    r = PF.purge_deleted_contacts("live")
    assert (r["eligible"], r["purged"]) == (2, 2) and "failed" not in r
    assert [e[1] for e in log if e[0] == "rag_delete"] == ["pim:12", "monica:77", "pim:5", "monica:77"]
    assert {row[0] for row in _audit() if row[3] == "person.forget.done"} == {"system"}


def test_a_trash_purge_that_fails_is_reported_and_does_not_stop_the_others(world, monkeypatch):
    log, state = world
    monkeypatch.setenv("PIM_TRASH_PURGE", "on")
    state["trash"] = [{"scope": "bob", "id": 12}, {"scope": "alice", "id": 5}]
    calls = {"n": 0}

    def flaky(doc, src, user):
        calls["n"] += 1
        if user == "bob":
            raise E.Unreachable("down")
        return 1
    monkeypatch.setattr(PF, "_rag_delete", flaky)
    r = PF.purge_deleted_contacts("live")
    assert (r["eligible"], r["purged"], r["failed"]) == (2, 1, 1)


def test_the_nightly_retention_run_carries_the_deleted_contacts_class(world, monkeypatch):
    monkeypatch.setattr(RET, "ADAPTERS", {})
    monkeypatch.setattr(RET, "load_prefs", lambda user=None: {})
    out = RET.run_all("dry_run")
    assert out[-1]["class"] == "deleted_contacts" and out[-1]["enabled"] is False


def test_a_live_forget_queues_the_markdown_copies_even_when_the_index_held_nothing(client, world, monkeypatch):
    monkeypatch.setattr(PF, "_rag_delete", lambda doc, src, user: 0)
    b = client.post("/v1/people/12/forget", headers=BOB, json={"confirm": "12"}).json()
    assert b["status"] == "erased"
    keys = [p[0] for q, p in FAKE_DB.executed if "INSERT INTO brain_settings" in " ".join(q.split()) and "forgotten-doc:" in str(p[0])]
    assert keys == ["forgotten-doc:bob:pim:pim:12", "forgotten-doc:bob:monica:monica:77"]
    # the report no longer says the files are already gone: they are queued for the ingest cycle
    assert any("queued durably" in n and "next cycle" in n for n in b["not_removed"])


def test_a_dry_run_queues_nothing(client, world):
    client.post("/v1/people/12/forget", headers=BOB, json={})
    assert not [1 for q, p in FAKE_DB.executed if "forgotten-doc:" in str(p)]


def test_the_queue_is_published_to_the_service_only(client, world):
    FAKE_DB.handler = lambda sql, params: [({"user": "bob", "source": "pim", "doc_id": "pim:12"},), ({"junk": 1},)] \
        if "forgotten-doc" in str(params) else None
    r = client.get("/v1/internal/forgotten-docs", headers=CALLERS["service-all"])
    assert r.status_code == 200 and r.json() == {"docs": [{"user": "bob", "source": "pim", "doc_id": "pim:12"}]}
    assert client.get("/v1/internal/forgotten-docs", headers=BOB).status_code in (401, 403)


def test_the_trash_purge_names_its_retention_and_a_restored_person_is_left_alone(world, monkeypatch):
    log, state = world
    monkeypatch.setenv("PIM_TRASH_PURGE", "on")
    state["trash"] = [{"scope": "bob", "id": 12}]
    PF.purge_deleted_contacts("live")
    sent = [e[2] for e in log if e[1:2] == ("/v1/pim/admin/forget-person",)]
    assert sent == [{"scope": "bob", "person_id": 12, "dry_run": False, "only_if_trashed_days": 30}]
    # restored between the list and the delete: the refs say so, nothing is touched
    log.clear()
    state["refs"] = {"found": True, "kind": "external", "deleted": False, "legacy_ref": None}
    r = PF.purge_deleted_contacts("live")
    assert r["purged"] == 0 and not [e for e in log if e[0] in ("rag_delete", "assist")]
    # restored after the refs check: eri-pim answers skipped and the person is not reported as purged
    log.clear()
    state["refs"] = {"found": True, "kind": "external", "deleted": True, "legacy_ref": None}
    monkeypatch.setattr(PF, "_pim_call", lambda path, body: {"skipped": True, "removed": 0} if path.endswith("forget-person") else
                        ({"found": True, "kind": "external", "deleted": True} if path.endswith("person-refs") else
                         {"people": [{"scope": "bob", "id": 12}]}))
    monkeypatch.setattr(PF, "_assist", lambda b: {"counts": {}})
    r = PF.purge_deleted_contacts("live")
    assert r["eligible"] == 1 and r["purged"] == 0
