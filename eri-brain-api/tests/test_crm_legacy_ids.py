# SPDX-License-Identifier: MPL-2.0
"""`GET /v1/crm/contacts/{id}/legacy-ids`: under which ids the indexed documents of a contact are keyed. Invented data."""
import pytest

from conftest import CALLERS, FAKE_DB

ALICE = CALLERS["oidc-alice"]
BOB = CALLERS["oidc-bob"]


def _row(ref):
    def handler(sql, params):
        if " ".join(sql.split()).startswith("SELECT legacy_ref FROM pim.person"):
            handler.params = params
            return [] if ref is False else [(ref,)]
        return None
    return handler


def test_the_external_crm_keeps_its_own_id(client, monkeypatch):
    monkeypatch.setenv("CRM_BACKEND", "external")
    r = client.get("/v1/crm/contacts/12/legacy-ids", headers=ALICE)
    assert r.status_code == 200 and r.json()["monica_ids"] == [12] and r.json()["backend"] == "external"


@pytest.mark.parametrize("ref,ids", [("src:crm:7", [7]), ("crm:7", [7]), ("src-a:crm:123456", [123456]), (None, []), ("whatever", [])])
def test_with_eri_pim_the_old_id_comes_from_the_legacy_reference(client, monkeypatch, ref, ids):
    monkeypatch.setenv("CRM_BACKEND", "pim")
    h = _row(ref)
    FAKE_DB.handler = h
    r = client.get("/v1/crm/contacts/12/legacy-ids", headers=ALICE)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b == {"backend": "pim", "pim_id": 12, "found": True, "monica_ids": ids}
    assert h.params == (12, "alice")                         # scoped to the caller's own scope


def test_a_person_that_is_not_there_has_no_old_id(client, monkeypatch):
    monkeypatch.setenv("CRM_BACKEND", "pim")
    FAKE_DB.handler = _row(False)
    b = client.get("/v1/crm/contacts/99/legacy-ids", headers=ALICE).json()
    assert b["found"] is False and b["monica_ids"] == []


def test_another_persons_contact_is_refused(client, monkeypatch):
    monkeypatch.setenv("CRM_BACKEND", "pim")
    FAKE_DB.handler = _row("src:crm:7")
    assert client.get("/v1/crm/contacts/12/legacy-ids", params={"user_id": "alice"}, headers=BOB).status_code in (403, 404)
