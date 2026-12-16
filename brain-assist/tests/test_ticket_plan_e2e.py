# SPDX-License-Identifier: MPL-2.0
"""«Prepara un piano» on a ticket: end-to-end story (SPEC §85, §95.1).

The plan mode for «Fai lavorare ERI»: the session opens in read-only exploration,
then proposes tasks and waits for approval. The ticket stays in its status while
ERI only plans. When approved via «Esegui il piano», the session runs the tasks
and the ticket moves to «In corso».

Fictional people and projects only (alice, bob, carol, dave; «Acme»).
"""
import asyncio

import httpx

from test_ticket_eri import (  # noqa: F401
    Tickets, A1, A2, GH, P1, P3, TID, TID3, WS, _ok, _url, PNG, tickets
)
from test_spaces_code import H, world  # noqa: F401 - the fixture

from assist.code import service as svc


def test_plan_runs_as_the_person(client, world, tickets):  # noqa: F811
    """bob POSTs «Prepara un piano» on the ticket. Assert: the runner's POST
    /sessions body has session_mode == "plan", owner == the work space's scope,
    and actor == "bob"; the ticket reads/writes to eri-brain-api were made as_user
    == "bob" with via == "eri:code"; the ticket is keeps its person assigned and
    keeps its status (not moved to in_progress); a «planning» comment was posted
    by bob with as_eri: True."""
    out = _ok(client.post(_url(), headers=H("bob")))
    assert out["started"] is True

    # Check the runner call: code_mode == "plan", owner == space scope, actor == "bob"
    create = world["runner"].of("POST", "/sessions")[-1][2]
    assert create["code_mode"] == "plan"
    assert create["openspec_init"] is True
    assert create["owner"] == "w-7k2m9q4z"  # the work space's scope_id
    assert create["actor"] == "bob"

    # Ticket state: person kept, status kept as "todo" (not "in_progress")
    t = tickets.t[TID]
    assert t["assignee"] == "bob"                 # SPEC §778.4: the person stays responsible
    assert t["status"] == "todo"
    assert t["status_category"] == "unstarted"

    # eri-brain-api writes were made as bob via eri:code
    writes = [c for c in tickets.calls if c[0] in ("PATCH", "POST")]
    assert all(c[2] == "bob" and c[3] == "eri:code" for c in writes)

    # A «planning» comment was written as bob with as_eri: True
    eri_comments = tickets.eri_comments()
    assert len(eri_comments) >= 1
    assert any("plan" in c["body"].lower() for c in eri_comments)


def test_plan_is_posted_in_the_ticket(client, world, tickets):  # noqa: F811
    """After starting the plan, drive the session's plan events. Assert: exactly
    ONE new comment on the ticket, written as bob with as_eri True, whose body
    contains the proposal text and each task text."""
    out = _ok(client.post(_url(), headers=H("bob")))
    sid = out["session"]["id"]

    # Track initial comments
    initial_count = len(tickets.eri_comments())

    # Simulate the plan proposal via the session service (same as test_plan_first_then_execute)
    asyncio.run(svc.handle(sid, {"type": "plan", "seq": 1, "plan": {"state": "proposed", "revision": 0,
                                                                     "total": 2}}))
    asyncio.run(svc.handle(sid, {"type": "done", "seq": 2, "status": "ok", "text": "Piano pronto",
                                 "plan": {"state": "proposed", "total": 2}}))

    # Exactly one new comment should have been posted
    eri_comments = tickets.eri_comments()
    assert len(eri_comments) == initial_count + 1

    # The new comment contains the proposal and task texts
    plan_comment = eri_comments[-1]
    assert plan_comment["author"] == "agent:eri"
    # written for the person who drives the session, as ERI
    last = [c for c in tickets.calls if c[0] == "POST" and c[1] == "comments"][-1]
    assert last[2] == "bob" and last[3] == "eri:code" and last[4]["as_eri"] is True
    body = plan_comment["body"]

    # Verify the proposal text is in the comment
    assert "risposta che arriva in 1 s" in body  # from the fake plan docs

    # Verify task texts are in the comment
    assert "Alzare il timeout del login" in body
    assert "Test sul telefono" in body


def test_plan_refused_with_the_real_reason(client, world, tickets):  # noqa: F811
    """The runner answers POST /sessions with 403 and the full_access_owner error.
    POST «Prepara un piano» must answer 403 with error code code.full_access_owner
    (not 502) and the message/reason present. Also: no session left linked to the
    ticket and no «planning» comment written."""
    original_handle = world["runner"].handle

    def runner_403(req):
        if req.method == "POST" and req.url.path == "/sessions":
            return httpx.Response(403, json={
                "error": {
                    "code": "runner.full_access_owner",
                    "message": "full access is only available to profile 'alice'"
                }
            })
        return original_handle(req)

    world["runner"].fake.routes["POST runner/sessions"] = runner_403

    # Attempt to start a plan
    r = client.post(_url(), headers=H("bob"))
    assert r.status_code == 403
    data = r.json()
    assert data.get("error", {}).get("code") == "code.full_access_owner"
    assert "alice" in data.get("error", {}).get("message", "")

    # Verify no session was linked to the ticket and no planning comment
    t = tickets.t[TID]
    assert not any(lk.get("kind") == "code_session" for lk in t.get("links") or [])
    eri_comments = tickets.eri_comments()
    assert len(eri_comments) == 0


def test_plan_unavailable_reason_when_no_repo(client, world, tickets):  # noqa: F811
    """GET …/eri on the DOCS ticket (TID3, project P3) which has no repo/checkout:
    available False and a reason among REASONS with its reason_text; POST answers
    the matching 409/422 tickets.eri_<reason> code."""
    # GET shows unavailable and reason
    st = _ok(client.get(_url(TID3), headers=H("bob")))
    assert st["available"] is False
    assert st["reason"] == "no_repo"
    assert st["reason_text"] == "the project has no repository"

    # POST answers with 422 and tickets.eri_no_repo
    r = client.post(_url(TID3), headers=H("bob"))
    assert r.status_code == 422
    data = r.json()
    assert data.get("error", {}).get("code") == "tickets.eri_no_repo"
    assert "repository" in data.get("error", {}).get("message", "").lower()

    # Verify no session was started, no assignment, no comment
    t = tickets.t[TID3]
    assert t["assignee"] is None
    assert not any(lk.get("kind") == "code_session" for lk in t.get("links") or [])
    eri_comments = [c for c in t.get("comments") or [] if c["author"] == "agent:eri"]
    assert len(eri_comments) == 0
