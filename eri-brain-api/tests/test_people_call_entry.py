# SPDX-License-Identifier: MPL-2.0
"""`POST /v1/people/call-entry` and `/remove` (roadmap C2: a recorded call is one entry of the contact's timeline). Invented people;
eri-pim is replaced by a stand."""
import conftest  # noqa: F401  (puts the service on sys.path)
import pytest
from conftest import T_ALICE, bearer
from fastapi import HTTPException

from brain_api import people_ingest as pi

DAY = "2026-12-20"


class Stand:
    def __init__(self):
        self.rows = {}
        self.disabled = False
        self.deleted = []

    async def call(self, act, method, path, params=None, body=None):
        if self.disabled:
            raise HTTPException(404, "pim.interactions_disabled")
        if method == "POST" and path.endswith("/interactions"):
            pid = int(path.split("/")[-2])
            k = (pid, body["external_ref"])
            if k in self.rows:
                return {**self.rows[k], "created": False}
            self.rows[k] = {"id": len(self.rows) + 1, "person_id": pid, **body}
            return {**self.rows[k], "created": True}
        if method == "GET" and path.endswith("/interactions"):
            pid = int(path.split("/")[-2])
            return {"interactions": [r for (p, _), r in self.rows.items() if p == pid and r["source"] == (params or {}).get("source", r["source"])]}
        if method == "DELETE":
            rid = int(path.rsplit("/", 1)[1])
            self.rows = {k: r for k, r in self.rows.items() if r["id"] != rid}
            self.deleted.append(rid)
            return {"deleted": 1}
        raise AssertionError((method, path))


@pytest.fixture
def stand(monkeypatch):
    s = Stand()
    monkeypatch.setattr(pi._pim, "call", s.call)
    monkeypatch.setenv("CRM_BACKEND", "pim")
    monkeypatch.setenv("PEOPLE_INGEST", "on")
    monkeypatch.setenv("PEOPLE_INGEST_CALLS", "on")
    return s


def entry(client, **kw):
    body = {"user_id": "alice", "person_id": 5, "call_id": "call-1", "day": DAY, "summary": "Nova will send the quote on Monday.",
            "details": "send the quote (2026-12-22) · 2026-12-28 visit", **kw}
    return client.post("/v1/people/call-entry", json=body, headers=bearer(T_ALICE))


def test_off_until_its_own_switch(client, stand, monkeypatch):
    monkeypatch.delenv("PEOPLE_INGEST_CALLS")
    r = entry(client)
    assert r.status_code == 404 and r.headers["X-Error-Code"] == "people.calls_off" and not stand.rows


def test_one_entry_per_call_idempotent_and_a_call_note_row(client, stand):
    assert entry(client).json()["status"] == "written"
    assert entry(client).json()["status"] == "existing"
    assert entry(client, call_id="call-2").json()["status"] == "written"
    rows = list(stand.rows.values())
    assert len(rows) == 2
    r = rows[0]
    assert r["kind"] == "call" and r["source"] == "call_note" and r["date"] == DAY and r["external_ref"] == pi.call_ref("call-1")
    assert r["summary"] == "Nova will send the quote on Monday." and "2026-12-22" in r["description"]
    assert "call-1" not in r["external_ref"]                    # a hash, not the id


def test_text_is_cleaned_and_a_call_without_words_is_refused(client, stand):
    entry(client, summary='She said "ring me" on +1 555 010 0111, mail dora@example.org', details="x" * 900)
    r = next(iter(stand.rows.values()))
    assert '"' not in r["summary"] and "555" not in r["summary"] and "@" not in r["summary"] and len(r["description"]) <= 300
    bad = entry(client, summary="  ", call_id="c3")
    assert bad.status_code == 422 and bad.headers["X-Error-Code"] == "people.calls_need_summary"
    assert entry(client, day="yesterday").status_code == 422


def test_inert_when_the_service_switch_is_off(client, stand):
    stand.disabled = True
    assert entry(client).json() == {"user_id": "alice", "inert": True}


def test_undo_removes_only_that_calls_entry(client, stand):
    entry(client)
    entry(client, call_id="call-2")
    r = client.post("/v1/people/call-entry/remove", json={"user_id": "alice", "person_id": 5, "call_id": "call-1"}, headers=bearer(T_ALICE))
    assert r.json()["status"] == "removed" and len(stand.rows) == 1 and next(iter(stand.rows.values()))["external_ref"] == pi.call_ref("call-2")
    again = client.post("/v1/people/call-entry/remove", json={"user_id": "alice", "person_id": 5, "call_id": "call-1"}, headers=bearer(T_ALICE))
    assert again.json()["status"] == "none"
