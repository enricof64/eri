# SPDX-License-Identifier: MPL-2.0
"""`GET /v1/crm/export`: the proxy of the contacts export (a download or both texts). Invented people; eri-pim is a stand."""
import conftest  # noqa: F401  (puts the service on sys.path)
from conftest import T_ALICE, T_BOB, bearer

from brain_api import crm

ANSWER = {"user_id": "alice", "count": 1, "skipped": 0, "generated_on": "2026-12-27",
          "vcf": "BEGIN:VCARD\r\nVERSION:4.0\r\nFN:Nova Lindqvist\r\nEND:VCARD\r\n", "csv": "name\r\nNova Lindqvist\r\n"}


def stand(monkeypatch, calls):
    async def call(act, method, path, params=None, body=None):
        calls.append((method, path, dict(params or {})))
        return ANSWER
    monkeypatch.setattr(crm._pim, "call", call)
    monkeypatch.setenv("CRM_BACKEND", "pim")


def test_both_texts_or_one_file_as_a_download(client, monkeypatch):
    calls = []
    stand(monkeypatch, calls)
    r = client.get("/v1/crm/export?user_id=alice", headers=bearer(T_ALICE))
    assert r.status_code == 200 and r.json()["vcf"].startswith("BEGIN:VCARD") and r.json()["count"] == 1
    r = client.get("/v1/crm/export?user_id=alice&format=vcf", headers=bearer(T_ALICE))
    assert r.headers["content-type"].startswith("text/vcard")
    assert r.headers["content-disposition"] == 'attachment; filename="contacts-alice-2026-12-27.vcf"'
    assert r.headers["cache-control"] == "no-store" and "Nova Lindqvist" in r.text
    r = client.get("/v1/crm/export?user_id=alice&format=csv", headers=bearer(T_ALICE))
    assert r.headers["content-type"].startswith("text/csv") and r.text.startswith("name")
    assert all(m == "GET" and p == "/v1/crm/contacts-export" for m, p, _ in calls)


def test_another_persons_book_is_refused_and_the_old_backend_says_why(client, monkeypatch):
    calls = []
    stand(monkeypatch, calls)
    assert client.get("/v1/crm/export?user_id=alice", headers=bearer(T_BOB)).status_code == 403 and calls == []
    monkeypatch.setenv("CRM_BACKEND", "external")
    r = client.get("/v1/crm/export?user_id=alice", headers=bearer(T_ALICE))
    assert r.status_code == 503 and r.headers["X-Error-Code"] == "contacts.pim_required"
