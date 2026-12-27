# SPDX-License-Identifier: MPL-2.0
"""Audit P-4: one export per person (art. 15/20), its own route for administrators, nothing leaks across people."""
import io
import json
import zipfile

import pytest

from conftest import CALLERS, FAKE_DB, srv
from brain_api import erase as E
from brain_api import export as X

ALICE = CALLERS["oidc-alice"]
BOB = CALLERS["oidc-bob"]


@pytest.fixture
def world(monkeypatch):
    seen_scopes = []

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT id::text, payload FROM mem0_memories"):
            seen_scopes.append(params[0])
            if params[0] == ["bob"]:
                return [("m1", {"type": "memory", "user_id": "bob", "data": "invented fact"}),
                        ("j1", {"type": "journal", "user_id": "bob", "data": "invented diary"}),
                        ("s1", {"type": "coding_session", "user_id": "bob", "data": "invented session"})]
            return [("a1", {"type": "memory", "user_id": "alice", "data": "alice only"})]
        if s.startswith("SELECT user_id, display_name, kind, emails, persona_prompt, assistant_name, created_at FROM brain_users"):
            return [("bob", "Bob", "human", [], None, "Nova", None)]
        if s.startswith("SELECT row_to_json(t) FROM brain_notes"):
            return [({"id": 1, "owner": params[0][0], "title": "invented note"},)]
        return None
    FAKE_DB.handler = handler

    def fake_call(base, path, headers, body, who):
        if path == "/v1/admin/export-scope":
            return {"rows": [{"doc_id": "d1", "source": "notes", "text": "doc text", "user_id": body["user_id"]}], "next": None}
        return {"stores": {"history.sqlite": {"conversations": [{"id": "c1"}]}}}
    monkeypatch.setattr(X, "_call", fake_call)
    monkeypatch.setattr(X, "_assist_token", lambda: "tok")
    return seen_scopes


def _zip(resp):
    return zipfile.ZipFile(io.BytesIO(resp.content))


def test_a_person_exports_only_their_own_data(client, world):
    r = client.get("/v1/me/export", headers=BOB)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip" and r.headers["cache-control"] == "no-store"
    z = _zip(r)
    names = set(z.namelist())
    assert {"README.txt", "MANIFEST.json", "memories.jsonl", "journal.jsonl", "sessions.jsonl", "documents.jsonl",
            "notes.jsonl", "assist.json", "profile.json"} <= names
    assert "invented fact" in z.read("memories.jsonl").decode() and "invented diary" in z.read("journal.jsonl").decode()
    assert "invented session" in z.read("sessions.jsonl").decode()
    assert "doc text" in z.read("documents.jsonl").decode()
    assert "alice only" not in b"".join(z.read(n) for n in names).decode()
    assert world == [["bob"]]                       # the query was scoped to the caller, nothing else
    man = json.loads(z.read("MANIFEST.json"))
    assert man["errors"] == {} and man["files"]["memories.jsonl"] == 1
    assert "embedding" in z.read("README.txt").decode().lower()
    assert json.loads(z.read("profile.json"))[0]["assistant_name"] == "Nova"      # the person's own name is theirs to take


def test_the_export_is_audited_without_content(client, world):
    client.get("/v1/me/export", headers=BOB)
    rows = [p for q, p in FAKE_DB.executed if "INSERT INTO brain_admin_audit" in " ".join(q.split())]
    assert rows and rows[-1][3] == "export.self" and "invented" not in repr(rows)


def test_an_unreachable_service_is_a_gap_in_the_manifest_not_a_refusal(client, world, monkeypatch):
    def down(base, path, headers, body, who):
        raise E.Unreachable("brain-assist unreachable (ConnectError)")
    monkeypatch.setattr(X, "_call", down)
    r = client.get("/v1/me/export", headers=BOB)
    assert r.status_code == 200
    man = json.loads(_zip(r).read("MANIFEST.json"))
    assert set(man["errors"]) >= {"documents", "assist"} and man["files"]["memories.jsonl"] == 1


def test_admin_route_exports_for_another_person_and_is_audited(client, world):
    r = client.get("/v1/admin/export/user/bob", headers=ALICE)
    assert r.status_code == 200, r.text
    assert "invented fact" in _zip(r).read("memories.jsonl").decode()
    rows = [p for q, p in FAKE_DB.executed if "INSERT INTO brain_admin_audit" in " ".join(q.split())]
    assert rows[-1][2] == "bob" and rows[-1][3] == "export.admin" and rows[-1][0] == "alice"


def test_admin_route_refuses_everybody_else(client, world):
    for who in (BOB, CALLERS["service-all"], CALLERS["no-token"]):
        assert client.get("/v1/admin/export/user/bob", headers=who).status_code in (401, 403)


def test_impersonation_cannot_reach_either_export_but_the_admin_route_is_the_admins_own():
    from brain_core.auth import impersonation as imp
    assert imp._ALWAYS_DENIED.search("/v1/me/export") and imp._ALWAYS_DENIED.search("/v1/admin/export/user/bob")


def test_the_primary_user_can_be_exported_though_not_erased(client, world):
    assert client.get("/v1/admin/export/user/alice", headers=ALICE).status_code == 200


def test_assist_not_installed_is_skipped_in_the_manifest_not_an_error(client, world, monkeypatch):
    monkeypatch.setenv("ASSIST_URL", "")
    r = client.get("/v1/me/export", headers=BOB)
    z = _zip(r)
    man = json.loads(z.read("MANIFEST.json"))
    assert "assist" not in man["errors"] and "assist" in man["skipped"] and "assist.json" not in z.namelist()


def _pim_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return buf.getvalue()


def test_the_export_carries_the_contacts_of_eri_pim(client, world, monkeypatch):
    from brain_api import pim_client as P
    seen = []

    def fake(act, method, path, *, params=None, body=None):
        seen.append((path, body))
        return _pim_zip({"addressbooks/bob/contacts/_all.vcf": "BEGIN:VCARD\r\nFN:Nova Example\r\nEND:VCARD\r\n",
                         "brain-data/bob.json": json.dumps({"scope": "bob", "notes": [{"body": "invented note"}]}),
                         "../escape": "x"})
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", "x" * 40)
    monkeypatch.setattr(P, "call_bytes_sync", fake)
    r = client.get("/v1/me/export", headers=BOB)
    z = _zip(r)
    assert seen == [("/v1/pim/admin/export-scope", {"scopes": ["bob"]})]
    assert "Nova Example" in z.read("pim/addressbooks/bob/contacts/_all.vcf").decode()
    assert "invented note" in z.read("pim/brain-data/bob.json").decode()
    assert not any(".." in n for n in z.namelist())
    man = json.loads(z.read("MANIFEST.json"))
    assert man["files"]["pim"] == 2 and man["errors"] == {}
    assert "pim/" in z.read("README.txt").decode()
    rows = [p for q, p in FAKE_DB.executed if "INSERT INTO brain_admin_audit" in " ".join(q.split())]
    assert "Nova" not in repr(rows) and "invented" not in repr(rows)


def test_eri_pim_not_configured_is_skipped_and_down_is_a_gap(client, world, monkeypatch):
    from fastapi import HTTPException

    from brain_api import pim_client as P
    monkeypatch.delenv("ERI_PIM_ACTOR_SECRET", raising=False)
    man = json.loads(_zip(client.get("/v1/me/export", headers=BOB)).read("MANIFEST.json"))
    assert man["skipped"]["pim"] == E.PIM_ABSENT and "pim" not in man["errors"]

    def down(*a, **k):
        raise HTTPException(502, "eri-pim unreachable (ConnectError)")
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", "x" * 40)
    monkeypatch.setattr(P, "call_bytes_sync", down)
    r = client.get("/v1/me/export", headers=BOB)
    assert r.status_code == 200
    man = json.loads(_zip(r).read("MANIFEST.json"))
    assert "pim" in man["errors"] and man["files"]["memories.jsonl"] == 1

    def off(*a, **k):
        raise HTTPException(404, "pim.disabled")
    monkeypatch.setattr(P, "call_bytes_sync", off)
    man = json.loads(_zip(client.get("/v1/me/export", headers=BOB)).read("MANIFEST.json"))
    assert man["skipped"]["pim"] == E.PIM_OFF and "pim" not in man["errors"]
