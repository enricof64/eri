# SPDX-License-Identifier: MPL-2.0
"""`POST /v1/crm/import`: the proxy of the vCard import (preview first). Invented people; eri-pim is a stand."""
import conftest  # noqa: F401  (puts the service on sys.path)
from conftest import T_ALICE, T_BOB, bearer

from brain_api import crm

VCF = "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Nova Lindqvist\r\nEND:VCARD\r\n"


def stand(monkeypatch, calls, created=0):
    async def call(act, method, path, params=None, body=None):
        calls.append((method, path, dict(body or {})))
        return {"dry_run": not body["apply"], "total": 1, "new": 1, "created": created if body["apply"] else 0}
    monkeypatch.setattr(crm._pim, "call", call)
    monkeypatch.setenv("CRM_BACKEND", "pim")


def test_preview_is_the_default_and_apply_is_passed_on(client, monkeypatch):
    calls = []
    stand(monkeypatch, calls, created=1)
    r = client.post("/v1/crm/import", json={"user_id": "alice", "vcf": VCF}, headers=bearer(T_ALICE))
    assert r.status_code == 200 and r.json()["dry_run"] is True and r.json()["created"] == 0
    assert calls[-1] == ("POST", "/v1/crm/contacts-import", {"user_id": "alice", "vcf": VCF, "apply": False})
    r = client.post("/v1/crm/import", json={"user_id": "alice", "vcf": VCF, "apply": True}, headers=bearer(T_ALICE))
    assert r.json()["created"] == 1 and calls[-1][2]["apply"] is True


def test_another_persons_book_empty_files_and_the_old_backend(client, monkeypatch):
    calls = []
    stand(monkeypatch, calls)
    assert client.post("/v1/crm/import", json={"user_id": "alice", "vcf": VCF}, headers=bearer(T_BOB)).status_code == 403 and calls == []
    assert client.post("/v1/crm/import", json={"user_id": "alice", "vcf": ""}, headers=bearer(T_ALICE)).status_code == 422
    monkeypatch.setenv("CRM_BACKEND", "external")
    r = client.post("/v1/crm/import", json={"user_id": "alice", "vcf": VCF}, headers=bearer(T_ALICE))
    assert r.status_code == 503 and r.headers["X-Error-Code"] == "contacts.pim_required"
