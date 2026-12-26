# SPDX-License-Identifier: MPL-2.0
"""Issue triage (SPEC §1002) on a REAL Postgres: the SQL of ticket_triage.py.

A stranger's issue is triaged: the internal note is a comment that never enters the outbox, a public reply is
ONE `create_comment` row with origin=triage (held or pending), and the limits are counted from events so a
second worker or a restart sees them. A trusted author's ticket cannot be triaged. Fictional data only."""
from __future__ import annotations

import pytest

from test_ticket_quarantine_real import apply, issue, world as quarantine_world  # the quarantine test's fixture
import tickets_harness as hx


@pytest.fixture
def world(quarantine_world):
    return quarantine_world


def body(verdict="need_info", mode="held", h="a" * 16, reply=True, **kw):
    d = {"content_hash": h, "verdict": verdict, "note": "Internal analysis."}
    if reply:
        d["reply"] = {"mode": mode, "template": "need_info", "lang": "en", "params": {"questions": ["steps"]},
                      "body": "Thanks for the report."}
    d.update(kw)
    return d


def post(w, tid, **kw):
    return w.c.post(f"/v1/internal/tickets/triage/{tid}/outcome", headers=hx.SVC, json=body(**kw))


def outbox(w, tid):
    return w.sql("SELECT op, state, fields FROM brain_sync_outbox WHERE ticket_id=%s ORDER BY id", (tid,), fetch=True)


def test_internal_note_never_enters_the_outbox_and_reply_is_one_row(world):
    w = world
    tid = apply(w, issue())["ticket_id"]
    r = post(w, tid)
    assert r.status_code == 200 and r.json()["reply"] == "held"
    rows = outbox(w, tid)
    assert [(o, s) for o, s, _ in rows] == [("create_comment", "held")]
    assert rows[0][2]["origin"] == "triage" and rows[0][2]["template"] == "need_info"
    cs = w.sql("SELECT author, body FROM brain_ticket_comments WHERE ticket_id=%s ORDER BY created_at", (tid,), fetch=True)
    assert ("agent:eri", "Internal analysis.") in cs
    internal = w.sql("SELECT id FROM brain_ticket_comments WHERE ticket_id=%s AND body='Internal analysis.'",
                     (tid,), fetch=True)[0][0]
    assert all(f.get("comment_id") != internal for _, _, f in rows)
    # model output built from a stranger's text stays external data for every reader, approved or not
    assert {t for (t,) in w.sql("SELECT trust FROM brain_ticket_comments WHERE ticket_id=%s AND author='agent:eri'",
                                (tid,), fetch=True)} == {"external"}
    assert "triage:needs-info" in w.sql("SELECT labels FROM brain_tickets WHERE id=%s", (tid,), fetch=True)[0][0]


def test_state_follows_the_events(world):
    w = world
    tid = apply(w, issue())["ticket_id"]
    s0 = w.c.get(f"/v1/internal/tickets/triage/{tid}/state", headers=hx.SVC).json()
    assert s0["stranger"] is True and s0["last_hash"] is None and s0["counts"]["ticket"] == 0
    assert post(w, tid, mode="pending").json()["reply"] == "pending"
    s1 = w.c.get(f"/v1/internal/tickets/triage/{tid}/state", headers=hx.SVC).json()
    assert s1["last_hash"] == "a" * 16 and s1["counts"]["ticket"] == 1 and s1["counts"]["hour"] == 1
    assert s1["counts"]["last_reply_verdict"] == "need_info"


def test_limits_are_enforced_in_the_transaction(world):
    w = world
    tid = apply(w, issue())["ticket_id"]
    assert post(w, tid).json()["reply"] == "held"
    again = post(w, tid, h="b" * 16).json()                       # same verdict: refused
    assert again["reply"] == "none" and again["refused"] == "same_verdict"
    assert len(outbox(w, tid)) == 1
    other = post(w, tid, verdict="reproduced", h="c" * 16).json()  # cooldown (10 minutes)
    assert other["refused"] == "cooldown"


def test_hourly_limit_is_global(world):
    w = world
    c = w.client(TICKETS_TRIAGE_MAX_PER_HOUR="2")
    ids = [apply(w, issue(), c=c)["ticket_id"] for _ in range(3)]
    got = [c.post(f"/v1/internal/tickets/triage/{t}/outcome", headers=hx.SVC, json=body()).json() for t in ids]
    assert [g["reply"] for g in got] == ["held", "held", "none"] and got[2]["refused"] == "hour_limit"


def test_suspicious_never_replies(world):
    w = world
    tid = apply(w, issue())["ticket_id"]
    r = post(w, tid, suspicious=True, verdict="unsafe").json()
    assert r["reply"] == "none" and outbox(w, tid) == []


def test_a_trusted_ticket_is_not_triaged(world):
    w = world
    tid = apply(w, issue(author="maint", author_association="OWNER"))["ticket_id"]
    r = post(w, tid)
    assert r.status_code == 409 and hx.code(r) == "triage.not_external"
    assert outbox(w, tid) == []


def test_unknown_ticket(world):
    r = post(world, "tk_" + "0" * 26)
    assert r.status_code == 404


def test_a_held_reply_on_a_quarantined_ticket_reaches_the_held_list_and_publish_makes_it_pending(world):
    w = world
    tid = apply(w, issue())["ticket_id"]
    assert w.sql("SELECT quarantine FROM brain_tickets WHERE id=%s", (tid,), fetch=True)[0][0] == "pending"
    assert post(w, tid, mode="held").json()["reply"] == "held"
    held = w.c.get(f"/v1/spaces/{w.ws}/sync/held", headers=hx.H("bob"))
    assert held.status_code == 200, held.text
    rows = [h for h in held.json()["held"] if h["ticket_id"] == tid]
    assert len(rows) == 1 and rows[0]["author"] == "agent:eri"
    pub = w.c.post(f"/v1/spaces/{w.ws}/sync/comments/{rows[0]['comment_id']}/publish", headers=hx.H("bob"))
    assert pub.status_code == 200, pub.text
    (op, state, fields), = outbox(w, tid)
    assert (op, state) == ("create_comment", "pending") and fields["published_by"] == "bob" and fields["origin"] == "triage"
