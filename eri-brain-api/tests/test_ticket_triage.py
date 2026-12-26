# SPDX-License-Identifier: MPL-2.0
"""Issue triage, eri-brain-api's half (SPEC §1002): the limits, the routes, and that an internal note never
reaches the outbox. The SQL runs against real Postgres in tests-realdb/test_ticket_triage_real.py.
Fictional people and repositories only."""
from __future__ import annotations

import pytest

import spaces_harness as shx
import ticket_sync as sync
import ticket_triage as tri
import tickets_harness as hx

LIM = tri.DEFAULT_LIMITS


def counts(**kw):
    return {"ticket": 0, "hour": 0, "day": 0, "last_reply_verdict": None, "since_last_s": None, **kw}


def test_first_reply_is_allowed():
    assert tri.decide_reply(counts(), "need_info", LIM) is None


@pytest.mark.parametrize("c,verdict,code", [
    (counts(ticket=3, last_reply_verdict="need_info", since_last_s=99999), "reproduced", "ticket_limit"),
    (counts(ticket=1, last_reply_verdict="need_info", since_last_s=99999), "need_info", "same_verdict"),
    (counts(ticket=1, last_reply_verdict="need_info", since_last_s=30), "reproduced", "cooldown"),
    (counts(hour=20), "need_info", "hour_limit"),
    (counts(day=100), "need_info", "day_limit"),
])
def test_refusals(c, verdict, code):
    assert tri.decide_reply(c, verdict, LIM) == code


def test_a_verdict_change_after_the_cooldown_is_allowed():
    c = counts(ticket=1, last_reply_verdict="need_info", since_last_s=LIM["cooldown_s"] + 1)
    assert tri.decide_reply(c, "reproduced", LIM) is None


def test_limits_from_env_ignore_garbage():
    assert tri.limits({"TICKETS_TRIAGE_MAX_PER_HOUR": "5", "TICKETS_TRIAGE_MAX_PER_DAY": "x",
                       "TICKETS_TRIAGE_MAX_PER_ISSUE": "-2"}) == {**LIM, "per_hour": 5}


class FakeStore:
    """The two triage methods of PgSyncStore, in memory."""

    def __init__(self):
        self.outcomes = []

    def triage_state(self, tid):
        return None if tid == "tk_missing" else {"ticket_id": tid, "stranger": True, "last_hash": None,
                                                 "last_verdict": None, "last_at": None, "counts": counts()}

    def triage_outcome(self, tid, body, lim):
        self.outcomes.append((tid, body, lim))
        return {"ok": True, "reply": "none"}


@pytest.fixture
def client():
    reg = shx.base_registry()
    store = shx.MemorySpaceStore(reg)
    for u in ("alice", "bob"):
        store.ensure_personal(u)
    tickets = hx.MemoryTicketStore(store)
    fake = FakeStore()
    c = hx.build_client(store, tickets, lambda: reg, sync_store=fake, env={"SPACES_ENABLED": "1"})
    return c, fake


def test_routes_need_the_service_credential(client):
    c, _ = client
    assert c.get("/v1/internal/tickets/triage/tk_x/state").status_code in (401, 403)
    assert c.post("/v1/internal/tickets/triage/tk_x/outcome", json={}).status_code in (401, 403, 422)


def test_state_and_outcome(client):
    c, fake = client
    assert c.get("/v1/internal/tickets/triage/tk_a/state", headers=hx.SVC).json()["stranger"] is True
    r = c.get("/v1/internal/tickets/triage/tk_missing/state", headers=hx.SVC)
    assert r.status_code == 404 and hx.code(r) == "triage.not_found"
    body = {"content_hash": "h" * 16, "verdict": "need_info", "note": "internal",
            "reply": {"mode": "held", "template": "need_info", "lang": "en", "params": {"name": "Eri"},
                      "body": "Thanks."}}
    r = c.post("/v1/internal/tickets/triage/tk_a/outcome", headers=hx.SVC, json=body)
    assert r.status_code == 200 and fake.outcomes[0][2] == LIM


def test_bad_verdict_and_bad_mode_are_refused(client):
    c, fake = client
    base = {"content_hash": "h" * 16, "verdict": "wat"}
    r = c.post("/v1/internal/tickets/triage/tk_a/outcome", headers=hx.SVC, json=base)
    assert r.status_code == 422 and hx.code(r) == "triage.bad_verdict"
    r = c.post("/v1/internal/tickets/triage/tk_a/outcome", headers=hx.SVC,
               json={**base, "verdict": "need_info", "reply": {"mode": "sent", "template": "t", "body": "x"}})
    assert r.status_code == 422 and not fake.outcomes


def test_the_outbox_never_queues_a_triage_event():
    class Cur:
        def execute(self, *a, **k):
            raise AssertionError("enqueue touched the database for a triage event")
    sync.enqueue(Cur(), {"via": "triage:eri", "kind": "comment", "ticket_id": "tk_x", "project_id": "pr_x",
                         "diff": {"comment_id": "tc_x"}})


def test_skipped_is_a_verdict_without_label_or_reply(client):
    c, fake = client
    r = c.post("/v1/internal/tickets/triage/tk_a/outcome", headers=hx.SVC,
               json={"content_hash": "h" * 16, "verdict": "skipped", "note": "sandbox unavailable"})
    assert r.status_code == 200 and fake.outcomes[0][1]["verdict"] == "skipped"
    assert "skipped" not in tri.LABEL_BY_VERDICT
