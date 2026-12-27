# SPDX-License-Identifier: MPL-2.0
"""Roadmap C2 ingest, the collecting half: pure rules, the job end to end with fake collectors and a fake eri-brain-api, the
candidates to confirm, who may do what, and what is written down. Invented people."""
import asyncio
import json
import logging
from pathlib import Path

import pytest

from assist import notify
from assist.people_ingest import collect, rules, runner, store
from conftest import bearer

TOK = "sbmcp_erin"
SECRET = "dora.zanzibar@example.org"
JOB = "/v1/internal/jobs/people-ingest"
H = {"Authorization": "Bearer int-tok"}


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("JOBS_STATE", str(tmp_path / "jobs.json"))
    monkeypatch.setenv("PEOPLE_INGEST_STORE", str(tmp_path / "ingest.sqlite"))
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    store.reset()
    fake.add_token(TOK, "erin", ["erin", "family"], name="phone")
    fake.add_token("sbmcp_cleo", "cleo", ["cleo", "family"], name="phone2")


def test_pure_rules():
    assert rules.mask("email", SECRET) == "d***@example.org"
    assert rules.mask("phone", "+15550100111") == "+15…111"
    assert rules.key_hash("erin", "email", SECRET) == rules.key_hash("erin", "email", " " + SECRET.upper())
    assert rules.key_hash("erin", "email", SECRET) != rules.key_hash("cleo", "email", SECRET)
    rows = [
        {"from": {"addr": SECRET}, "to": ["Erin <erin@example.org>"], "date": "2026-12-20T09:00:00Z", "triage": {"label": "people"}},
        {"from": {"addr": SECRET}, "to": ["erin@example.org"], "date": "2026-12-20T10:00:00Z", "triage": {"label": "people"}},
        {"from": {"addr": "erin@example.org"}, "to": ["Dora <" + SECRET + ">"], "date": "2026-12-20T11:00:00Z", "triage": {"label": "people"}},
        {"from": {"addr": "news@example.org"}, "to": ["erin@example.org"], "date": "2026-12-20T11:00:00Z", "triage": {"label": "newsletter"}},
        {"from": {"addr": "erin@example.org"}, "to": [f"u{i}@example.org" for i in range(5)], "date": "2026-12-20T12:00:00Z", "triage": {"label": "people"}},
    ]
    assert rules.mail_counts(rows, ["erin@example.org"]) == [{"email": SECRET, "day": "2026-12-20", "n_in": 2, "n_out": 1}]


class Brain:
    def __init__(self, monkeypatch):
        self.posts = []
        self.reply = None
        monkeypatch.setattr(runner, "post_batch", self.post)

    async def post(self, uid, source, items, dry_run):
        self.posts.append((source, items, dry_run))
        if self.reply:
            return self.reply(items)
        return {"results": [{"day": i["day"], "tag": i.get("tag", ""), "status": "written", "person_id": 5} for i in items]}


def mail(monkeypatch, items):
    async def f(uid, w):
        return items
    monkeypatch.setattr(collect, "mail_items", f)


def msgs(monkeypatch, items):
    async def f(uid, w):
        return items
    monkeypatch.setattr(collect, "messaging_items", f)


MAIL = [{"email": SECRET, "day": "2026-12-20", "n_in": 2, "n_out": 1}]


def test_off_until_a_person_turns_it_on(monkeypatch):
    b = Brain(monkeypatch)
    mail(monkeypatch, MAIL)
    assert asyncio.run(runner.job({"users": ["erin"]}))["users"]["erin"] == {"status": "off"}
    assert b.posts == []


def test_a_job_hands_over_counts_and_a_candidate_waits(client, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    assert client.put("/v1/people-ingest/prefs", json={"enabled": True, "sources": {"messaging": False, "mail": True}}, headers=bearer(TOK)).status_code == 200
    b = Brain(monkeypatch)
    mail(monkeypatch, MAIL)
    b.reply = lambda items: {"results": [{"day": i["day"], "tag": i["tag"], "status": "candidate", "why": "many", "person_ids": [5, 6]} for i in items]}
    r = client.post(JOB, json={}, headers=H).json()
    assert r["users"]["erin"]["sources"]["mail"]["counts"] == {"candidate": 1}
    assert [p[0] for p in b.posts] == ["mail"]                                 # messaging was switched off
    cands = client.get("/v1/people-ingest/candidates", headers=bearer(TOK)).json()["candidates"]
    assert len(cands) == 1 and cands[0]["label"] == "d***@example.org" and cands[0]["n"] == 3 and cands[0]["why"] == "many"
    assert [s["person_id"] for s in cands[0]["suggested"]] == [5, 6]
    # the store holds no address, and nothing the job logs does either
    raw = Path(store.path()).read_bytes()
    assert SECRET.encode() not in raw and b"zanzibar" not in raw
    assert "zanzibar" not in caplog.text


def test_confirming_links_and_the_next_run_writes_for_the_contact(client, fake, monkeypatch):
    client.put("/v1/people-ingest/prefs", json={"enabled": True, "sources": {"messaging": False, "mail": True}}, headers=bearer(TOK))
    b = Brain(monkeypatch)
    mail(monkeypatch, MAIL)
    b.reply = lambda items: {"results": [{"day": i["day"], "tag": i["tag"], "status": "candidate", "why": "many", "person_ids": [5, 6]} for i in items]}
    client.post(JOB, json={}, headers=H)
    cid = client.get("/v1/people-ingest/candidates", headers=bearer(TOK)).json()["candidates"][0]["id"]
    import httpx
    fake.routes["GET mem0/v1/crm/contacts/6"] = lambda r: httpx.Response(200, json={"contact": {"complete_name": "Person Six"}})
    fake.routes["GET mem0/v1/crm/contacts/5"] = lambda r: httpx.Response(200, json={"contact": {"complete_name": "Person Five"}})
    assert client.post(f"/v1/people-ingest/candidates/{cid}/confirm", json={"person_id": 6}, headers=bearer(TOK)).json()["state"] == "linked"
    assert client.get("/v1/people-ingest/candidates", headers=bearer(TOK)).json()["candidates"] == []
    b.reply = None
    client.post(JOB, json={}, headers=H)
    sent = b.posts[-1][1]
    assert sent == [{"person_id": 6, "day": "2026-12-20", "n_in": 2, "n_out": 1, "tag": sent[0]["tag"]}]    # the address itself is gone


def test_dismissed_is_never_asked_again(client, monkeypatch):
    client.put("/v1/people-ingest/prefs", json={"enabled": True, "sources": {"messaging": False, "mail": True}}, headers=bearer(TOK))
    b = Brain(monkeypatch)
    mail(monkeypatch, MAIL)
    b.reply = lambda items: {"results": [{"day": i["day"], "tag": i["tag"], "status": "candidate", "why": "near", "person_ids": [5]} for i in items]}
    client.post(JOB, json={}, headers=H)
    cid = client.get("/v1/people-ingest/candidates", headers=bearer(TOK)).json()["candidates"][0]["id"]
    assert client.post(f"/v1/people-ingest/candidates/{cid}/dismiss", headers=bearer(TOK)).json()["state"] == "dismissed"
    n = len(b.posts)
    client.post(JOB, json={}, headers=H)
    assert len(b.posts) == n or b.posts[-1][1] == []


def test_inert_when_the_backend_says_so(client, monkeypatch):
    client.put("/v1/people-ingest/prefs", json={"enabled": True, "sources": {"messaging": False, "mail": True}}, headers=bearer(TOK))
    b = Brain(monkeypatch)
    mail(monkeypatch, MAIL)
    b.reply = lambda items: {"inert": True, "results": []}
    r = client.post(JOB, json={}, headers=H).json()
    assert r["users"]["erin"]["status"] == "inert" and r["status"] == "ok"


def test_settings_validation_and_who_may_use_them(client):
    def put(tok=TOK, **kw):
        return client.put("/v1/people-ingest/prefs", json=kw, headers=bearer(tok))
    assert put(window_days=0).status_code == 422 and put(window_days=61).status_code == 422
    assert put(sources={"sms": True}).status_code == 422
    assert put(nope=1).status_code == 422
    assert put(enabled=True).status_code == 200
    assert client.get("/v1/people-ingest/candidates", headers={"Authorization": "Bearer int-tok"}).status_code in (401, 403)


def test_another_persons_candidate_is_not_found(client, monkeypatch):
    store.upsert_candidate("erin", "mail", "h1", "d***@example.org", "many", [5], "2026-12-20", 1)
    cid = store.pending("erin")[0]["id"]
    assert client.post(f"/v1/people-ingest/candidates/{cid}/dismiss", headers=bearer("sbmcp_cleo")).status_code == 404


def test_nothing_in_the_package_can_send():
    root = Path(rules.__file__).parent
    for f in root.glob("*.py"):
        src = f.read_text().lower()
        for word in ("send_text", "smtp", "sendmail", "send_message", "outbox", "notify.notify", "wa_outbound"):
            assert word not in src, (f.name, word)


class _Box:
    def __init__(self, kind="personal", row=None, agent=False, file=False):
        self.kind, self.row, self.is_agent, self.is_file = kind, row or {}, agent, file


def test_only_a_personal_mailbox_feeds_the_crm():
    assert rules.box_allowed(_Box())
    assert not rules.box_allowed(_Box(kind="work"))
    assert not rules.box_allowed(_Box(kind="shared"))
    assert not rules.box_allowed(_Box(row={"work": True}))
    assert not rules.box_allowed(_Box(agent=True)) and not rules.box_allowed(_Box(file=True))


def test_mail_items_skip_a_work_mailbox(monkeypatch):
    from assist.mailclient import service
    seen = []

    class St:
        def all_ids(self, since):
            return ["m1"]

        def get(self, mid):
            return {"from": {"addr": SECRET}, "to": ["erin@example.org"], "date": "2026-12-20T09:00:00Z", "triage": {"label": "people"}}

    class Acc:
        twin = None

    def box(name, kind):
        b = _Box(kind=kind)
        b.address, b.acc, b.name = "erin@example.org", Acc(), name
        return b

    async def boxes_of(uid):
        return [box("personal-1", "personal"), box("work-1", "work")]

    def store_for(b):
        seen.append(b.name)
        return St()

    monkeypatch.setattr(service, "boxes_of", boxes_of)
    monkeypatch.setattr(service, "store_for", store_for)
    out = asyncio.run(collect.mail_items("erin", 14))
    assert seen == ["personal-1"] and out == [{"email": SECRET, "day": "2026-12-20", "n_in": 1, "n_out": 0}]


def test_every_source_is_its_own_opt_in(client):
    assert client.get("/v1/people-ingest/prefs", headers=bearer(TOK)).json()["sources"] == {"messaging": False, "mail": False}


def test_window_is_incremental():
    assert rules.window_for(None, "2026-12-27", 14) == 14
    assert rules.window_for("2026-12-26", "2026-12-27", 14) == 3          # one day of news plus the overlap
    assert rules.window_for("2026-12-27", "2026-12-27", 14) == 2
    assert rules.window_for("2026-10-01", "2026-12-27", 14) == 14        # never more than the window
    assert rules.window_for("garbage", "2026-12-27", 14) == 14


def test_the_cursor_moves_only_after_a_real_clean_run(client, monkeypatch):
    client.put("/v1/people-ingest/prefs", json={"enabled": True, "sources": {"messaging": False, "mail": True}}, headers=bearer(TOK))
    b = Brain(monkeypatch)
    asked = []

    async def f(uid, w):
        asked.append(w)
        return MAIL
    monkeypatch.setattr(collect, "mail_items", f)
    client.post(JOB, json={"dry_run": True}, headers=H)
    assert store.cursor("erin", "mail") is None                           # a dry run reads, counts, and remembers nothing
    client.post(JOB, json={}, headers=H)
    assert store.cursor("erin", "mail") is not None and asked == [14, 14]
    client.post(JOB, json={}, headers=H)
    assert asked[-1] == 2                                                 # the next run reads only the overlap
    b.reply = lambda items: {"inert": True, "results": []}
    store.set_cursor("erin", "mail", "2026-12-01")
    client.post(JOB, json={}, headers=H)
    assert store.cursor("erin", "mail") == "2026-12-01"                   # an inert run does not advance it


def test_a_dry_run_prints_counts_only(client, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    client.put("/v1/people-ingest/prefs", json={"enabled": True, "sources": {"mail": True, "messaging": False}}, headers=bearer(TOK))
    Brain(monkeypatch)
    mail(monkeypatch, MAIL)
    r = client.post(JOB, json={"dry_run": True}, headers=H).json()
    assert r["users"]["erin"]["sources"]["mail"]["counts"] == {"written": 1}
    assert "zanzibar" not in json.dumps(r) and "zanzibar" not in caplog.text and store.pending("erin") == []
