# SPDX-License-Identifier: MPL-2.0
"""`POST /v1/people/ingest` and `/v1/people/photos/sync-all` (roadmap C2 ingest). Invented people; eri-pim is replaced by a stand."""
import logging
from pathlib import Path

import conftest  # noqa: F401  (puts the service on sys.path)
import pytest
from conftest import T_ALICE, T_BOB, bearer
from fastapi import HTTPException

from brain_api import people_ingest as pi

SECRET_MAIL = "dora.lindqvist@example.org"
SECRET_PHONE = "+15550100111"
DAY = "2026-12-20"


class Stand:
    def __init__(self):
        self.calls = []
        self.rows = {}              # (person, ref) -> row
        self.disabled = False
        self.refuse = set()

    async def call(self, act, method, path, params=None, body=None):
        self.calls.append((method, path, dict(body or {})))
        if method == "PATCH":
            self.patch_params = dict(params or {})
        if path == "/v1/crm/phone-index":
            return {"entries": [{"contact_id": 5, "phone": SECRET_PHONE}, {"contact_id": 6, "phone": "+15550100222"},
                                {"contact_id": 8, "phone": "5550100333"}]}
        if path == "/v1/crm/contacts":
            return {"contacts": [{"id": 5}, {"id": 6}, {"id": 7}]}
        if path.startswith("/v1/crm/contacts/"):
            pid = int(path.rsplit("/", 1)[1])
            em = {5: [SECRET_MAIL], 6: ["shared@example.org"], 7: ["shared@example.org"]}[pid]
            return {"fields": [{"type": "email", "value": e} for e in em] + [{"type": "phone", "value": "x"}]}
        if path == "/v1/pim/photo-links":
            return {"links": [{"person_id": 5}, {"person_id": 5}, {"person_id": 6}]}
        if method == "POST" and path.endswith("/interactions"):
            if self.disabled:
                raise HTTPException(404, "pim.interactions_disabled")
            pid = int(path.split("/")[-2])
            if pid in self.refuse:
                raise HTTPException(404, "not found")
            k = (pid, body["external_ref"])
            if k in self.rows:
                return {**self.rows[k], "created": False}
            self.rows[k] = {"id": len(self.rows) + 1, **body}
            return {**self.rows[k], "created": True}
        if method == "PATCH":
            for r in self.rows.values():
                if path.endswith(f"/{r['id']}"):
                    r.update(body)
            return {}
        raise AssertionError(path)


@pytest.fixture
def stand(monkeypatch):
    s = Stand()
    monkeypatch.setattr(pi._pim, "call", s.call)
    monkeypatch.setenv("CRM_BACKEND", "pim")
    monkeypatch.setenv("PEOPLE_INGEST", "on")
    return s


def post(client, body, tok=T_ALICE):
    return client.post("/v1/people/ingest", json={"user_id": "alice", **body}, headers=bearer(tok))


def test_pure_matching_is_exact_and_never_guesses():
    ix = pi.Index()
    ix.add(5, emails=["Dora@Example.org"], phones=["+1 555 0100 111"])
    ix.add(8, phones=["5550100333"])
    ix.add(6, emails=["twin@example.org"])
    ix.add(7, emails=["twin@example.org"])
    assert ix.match("email", " dora@example.ORG ") == ("one", [5])
    assert ix.match("email", "twin@example.org") == ("many", [6, 7])
    assert ix.match("phone", "001 555 0100 111") == ("one", [5])
    assert ix.match("phone", "5550100333") == ("near", [8])            # no country: a hint, never a match
    assert ix.match("phone", "+15550100333") == ("near", [8])
    assert ix.match("email", "nobody@example.org") == ("none", [])
    assert ix.match("email", "not an address") == ("none", [])


def test_off_by_default_and_needs_the_native_backend(client, monkeypatch):
    monkeypatch.delenv("PEOPLE_INGEST", raising=False)
    r = post(client, {"source": "mail", "items": []})
    assert r.status_code == 404 and r.headers["X-Error-Code"] == "people.ingest_off"
    monkeypatch.setenv("PEOPLE_INGEST", "on")
    monkeypatch.setenv("CRM_BACKEND", "external")
    r = post(client, {"source": "mail", "items": []})
    assert r.status_code == 503 and r.headers["X-Error-Code"] == "people.pim_required"


def test_writes_one_row_per_person_source_and_day_and_is_idempotent(client, stand):
    items = [{"email": SECRET_MAIL, "day": DAY, "n_in": 2, "tag": "a"}, {"phone": SECRET_PHONE, "day": DAY, "n_out": 1, "tag": "b"},
             {"person_id": 5, "day": DAY, "n_in": 1, "tag": "c"}]
    r = post(client, {"source": "messaging", "items": items})
    assert r.status_code == 200, r.text
    got = r.json()
    # the mail address and the phone are different keys of the same person: two rows of one day are NOT merged by address (the
    # pointers differ), the room-known item is its own key as well
    assert got["counts"] == {"written": 3}
    rows = [b for (m, p, b) in stand.calls if m == "POST" and p.endswith("/interactions")]
    assert {b["source"] for b in rows} == {"messaging"} and {b["kind"] for b in rows} == {"message"}
    assert all(b["external_ref"].startswith("ing:messaging:2026-12-20:") for b in rows)
    assert sorted(b["summary"] for b in rows) == ["×1 (↓0 ↑1)", "×1 (↓1 ↑0)", "×2 (↓2 ↑0)"]
    again = post(client, {"source": "messaging", "items": items}).json()
    assert again["counts"] == {"existing": 3}
    items[0]["n_in"] = 5
    grown = post(client, {"source": "messaging", "items": items}).json()
    assert grown["counts"] == {"updated": 1, "existing": 2}
    assert stand.patch_params == {"user_id": "alice"}      # the service reads the scope of a PATCH from the query


def test_the_same_target_and_day_is_one_row(client, stand):
    items = [{"person_id": 5, "day": DAY, "n_in": 1}, {"person_id": 5, "day": DAY, "n_in": 2, "n_out": 1}]
    got = post(client, {"source": "mail", "items": items}).json()
    assert got["counts"] == {"written": 1}
    assert [b["summary"] for (m, p, b) in stand.calls if m == "POST"] == ["×4 (↓3 ↑1)"]


def test_ambiguous_and_national_numbers_are_candidates_nothing_is_written(client, stand):
    items = [{"email": "shared@example.org", "day": DAY, "n_in": 1, "tag": "t1"},
             {"phone": "5550100333", "day": DAY, "n_in": 1, "tag": "t2"},
             {"email": "nobody@example.org", "day": DAY, "n_in": 1, "tag": "t3"}]
    got = post(client, {"source": "mail", "items": items}).json()
    by = {r["tag"]: r for r in got["results"]}
    assert (by["t1"]["status"], by["t1"]["why"], by["t1"]["person_ids"]) == ("candidate", "many", [6, 7])
    assert (by["t2"]["status"], by["t2"]["why"], by["t2"]["person_ids"]) == ("candidate", "near", [8])
    assert by["t3"]["status"] == "unmatched" and "person_ids" not in by["t3"]
    assert not [c for c in stand.calls if c[0] in ("POST", "PATCH")]


def test_dry_run_writes_nothing(client, stand):
    got = post(client, {"source": "mail", "dry_run": True, "items": [{"email": SECRET_MAIL, "day": DAY, "n_in": 1}]}).json()
    assert got["results"][0]["status"] == "would_write"
    assert not [c for c in stand.calls if c[0] in ("POST", "PATCH")]


def test_service_switch_off_is_inert_and_a_refused_person_is_counted(client, stand):
    stand.refuse = {5}
    got = post(client, {"source": "mail", "items": [{"person_id": 5, "day": DAY, "n_in": 1}]}).json()
    assert got["counts"] == {"refused": 1}
    stand.disabled = True
    got = post(client, {"source": "mail", "items": [{"person_id": 6, "day": DAY, "n_in": 1}]}).json()
    assert got["inert"] is True


@pytest.mark.parametrize("body", [
    {"source": "sms", "items": []},
    {"source": "mail", "items": [{"email": "a@b.co", "day": "2026-13-40"}]},
    {"source": "mail", "items": [{"day": DAY}]},
    {"source": "mail", "items": [{"person_id": 5, "email": "a@b.co", "day": DAY}]},
    {"source": "mail", "items": [{"email": "a@b.co", "phone": "+1555010011", "day": DAY}]},
])
def test_bad_requests_are_refused_before_anything_leaves(client, stand, body):
    assert post(client, body).status_code == 422
    assert stand.calls == []


def test_another_persons_scope_is_refused(client, stand):
    r = client.post("/v1/people/ingest", json={"user_id": "alice", "source": "mail", "items": []}, headers=bearer(T_BOB))
    assert r.status_code == 403 and stand.calls == []


def test_nothing_identifying_is_written_logged_or_sent_on(client, stand, caplog):
    caplog.set_level(logging.DEBUG)
    post(client, {"source": "mail", "items": [{"email": SECRET_MAIL, "day": DAY, "n_in": 1}, {"phone": SECRET_PHONE, "day": DAY, "n_in": 1}]})
    sent = repr([c for c in stand.calls if c[0] in ("POST", "PATCH")])
    for canary in (SECRET_MAIL, SECRET_PHONE.lstrip("+"), "dora", "lindqvist"):
        assert canary not in sent and canary not in caplog.text


def test_photos_sync_all_counts_each_linked_contact_once(client, stand, monkeypatch):
    from brain_api import people_photos
    seen = []

    async def fake(pid, req, act):
        seen.append(pid)
        if pid == 6:
            raise HTTPException(409, "people.no_photo_link")

    monkeypatch.setattr(people_photos, "sync_photo_days", fake)
    r = client.post("/v1/people/photos/sync-all", json={"user_id": "alice"}, headers=bearer(T_ALICE))
    assert r.json() == {"user_id": "alice", "linked": 2, "synced": 1, "failed": 1} and seen == [5, 6]


def test_the_module_cannot_send_anything():
    src = Path(pi.__file__).read_text()
    for word in ("send_text", "smtp", "sendmail", "wa_outbound", "eri-wa-outbound", "outbox", "reply("):
        assert word not in src.lower().replace("send_invitations", ""), word


# ── summaries (the day's short text, behind its own switch) ──────────────────────────────────

NOTE = "Dora and the user agreed to meet on 2026-12-28 at the park; the user will bring the map; open question: who books lunch."


def put_note(client, note, prev=None, n_in=3, person=5):
    it = {"person_id": person, "day": DAY, "n_in": n_in, "tag": "p5", "note": note}
    if prev is not None:
        it["prev_note_hash"] = prev
    return post(client, {"source": "messaging", "items": [it]}).json()


def test_note_is_ignored_while_its_switch_is_off(client, stand, monkeypatch):
    monkeypatch.delenv("PEOPLE_INGEST_SUMMARIES", raising=False)
    got = put_note(client, NOTE)
    assert got["counts"] == {"written": 1} and "note" not in got["results"][0]
    assert [b.get("description") for (m, p, b) in stand.calls if m == "POST" and p.endswith("/interactions")] == [None]


def test_note_is_written_once_and_is_idempotent(client, stand, monkeypatch):
    monkeypatch.setenv("PEOPLE_INGEST_SUMMARIES", "on")
    first = put_note(client, NOTE)["results"][0]
    assert first["note"] == "written" and first["note_hash"] == pi.note_hash(NOTE)
    row = next(iter(stand.rows.values()))
    assert row["description"] == NOTE and row["summary"] == "×3 (↓3 ↑0)"       # counts stay in `summary`
    again = put_note(client, NOTE, prev=first["note_hash"])["results"][0]
    assert again["note"] == "unchanged"
    assert not [c for c in stand.calls if c[0] == "PATCH"]


def test_a_changed_day_rewrites_the_note_only_when_the_row_still_holds_ours(client, stand, monkeypatch):
    monkeypatch.setenv("PEOPLE_INGEST_SUMMARIES", "on")
    h = put_note(client, NOTE)["results"][0]["note_hash"]
    new = put_note(client, "A later exchange moved the meeting to the 29th.", prev=h, n_in=6)["results"][0]
    assert new["note"] == "updated" and next(iter(stand.rows.values()))["description"].startswith("A later")


def test_a_person_edit_or_clear_pins_the_note(client, stand, monkeypatch):
    monkeypatch.setenv("PEOPLE_INGEST_SUMMARIES", "on")
    h = put_note(client, NOTE)["results"][0]["note_hash"]
    row = next(iter(stand.rows.values()))
    row["description"] = "my own words"                                        # the person edited it
    pinned = put_note(client, "Something else", prev=h)["results"][0]
    assert pinned["note"] == "pinned" and row["description"] == "my own words"
    row["description"] = ""                                                    # the person cleared it
    assert put_note(client, "Something else", prev=h)["results"][0]["note"] == "pinned" and row["description"] == ""
    row["description"] = "text of a lost store"
    assert put_note(client, "Something else")["results"][0]["note"] == "pinned"   # no memory of what we wrote: never overwrite


def test_note_is_cleaned_and_cut(client, stand, monkeypatch):
    monkeypatch.setenv("PEOPLE_INGEST_SUMMARIES", "on")
    dirty = 'She said "call me" at +1 555 010 0111 or dora@example.org, see https://example.org/x?t=1 account FR76 3000 6000 0112 3456 7890 189. ' + "x" * 400
    got = put_note(client, dirty)["results"][0]
    row = next(iter(stand.rows.values()))["description"]
    assert got["note"] == "written" and len(row) <= 300
    for bad in ('"', "@", "http", "555", "FR76", "3456"):
        assert bad not in row


def test_a_candidate_never_gets_a_note_and_dry_run_writes_nothing(client, stand, monkeypatch):
    monkeypatch.setenv("PEOPLE_INGEST_SUMMARIES", "on")
    cand = post(client, {"source": "mail", "items": [{"email": "shared@example.org", "day": DAY, "n_in": 1, "note": NOTE}]}).json()
    assert cand["counts"] == {"candidate": 1} and not stand.rows
    hit = post(client, {"source": "mail", "items": [{"email": SECRET_MAIL, "day": DAY, "n_in": 1, "note": NOTE}]}).json()
    assert hit["results"][0]["note"] == "written"           # an exact address match carries the note too
    stand.rows.clear()
    dry = post(client, {"source": "messaging", "dry_run": True, "items": [{"person_id": 5, "day": DAY, "n_in": 1, "note": NOTE}]}).json()
    assert dry["counts"] == {"would_write": 1} and not stand.rows and "note" not in dry["results"][0]
