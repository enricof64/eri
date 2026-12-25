# SPDX-License-Identifier: MPL-2.0
"""Tracker sync, OUTBOUND (SPEC §69, design work-phase2 §6.4–§6.8).

* the vendored rules agree with brain_core's;
* the GitHub provider's writes: bodies, closing a new issue, reopen reason,
  comments by REST id, an already deleted comment, validation errors final;
* the engine: only changed fields go out; a new issue carries the hidden
  marker and, after an unknown outcome, is found by it instead of created
  twice; comments by others than the connection's account are attributed;
  waits that do not count as attempts (issue not created yet, not imported,
  rate limits, rejected token) and final failures; serial writes ≥ 1 s apart
  within an hourly budget; the token never reaches eri-brain-api.
Fictional people and repositories only."""
import asyncio
import json
import time

import httpx
import pytest

from test_ticket_sync import API, CID, PID, REPO, TOKEN, WS, _issue, make_world

from assist.tickets.providers import Credential, ProviderError
from assist.tickets.providers.github import GitHubProvider
from assist.tickets.sync import engine, rules

TID = "tk_01JCCCCCCCCCCCCCCCCCCCCCCC"
RK = "github.com/acme-care/app"


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    return make_world(fake, monkeypatch, tmp_path)


def test_rules_match_brain_core():
    from brain_core.scopes import ticket_sync as ts
    assert rules.MAPPED == ts.MAPPED
    local = {"title": "A", "body": "B", "status_category": "review", "labels": ["x", "Y"], "assignee": "bob"}
    synced = {**local, "title": "old", "labels": ["Y"]}
    assert rules.outbound_fields(local, synced) == ts.outbound_fields(local, synced) == ["title", "labels"]
    assert rules.outbound_fields(local, None) == ts.outbound_fields(local, None)
    for b in ("", "Ciao", "Ciao\n\n" + ts.marker(TID)):
        assert rules.with_marker(b, TID) == ts.with_marker(b, TID)
        assert rules.strip_marker(b) == ts.strip_marker(b)
    for cat in ("done", "cancelled", "started"):
        assert rules.remote_state(cat) == ts.remote_state(cat)
    assert rules.attribution("x", "Al*ice") == ts.attribution("x", "Al*ice") == "**Alice** (via ERI Brain):\n\nx"


# ── provider writes ──────────────────────────────────────────────────────────

def test_github_writes(world):
    prov, cred = GitHubProvider(), Credential("pat", TOKEN, "https://api.github.test", "acme-bot")
    repo = prov.parse_ref(REPO)
    sent = []

    def rec(status, payload):
        def h(req):
            sent.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
            return httpx.Response(status, json=payload)
        return h
    world["gh_routes"](f"POST {API}/issues", rec(201, _issue(7)))
    world["gh_routes"](f"PATCH {API}/issues/7", rec(200, _issue(7, state="closed")))
    iss = _run(prov.create_issue(cred, repo, {"title": "T", "body": "B", "labels": ["bug"], "assignees": [],
                                              "state": "closed", "state_reason": "not_planned"}))
    assert iss.state == "closed"
    assert sent[0] == ("POST", "/repos/acme-care/app/issues", {"title": "T", "body": "B", "labels": ["bug"], "assignees": []})
    assert sent[1] == ("PATCH", "/repos/acme-care/app/issues/7", {"state": "closed", "state_reason": "not_planned"})
    _run(prov.update_issue(cred, repo, 7, {"state": "open", "state_reason": None}))
    assert sent[-1][2] == {"state": "open", "state_reason": "reopened"}
    cm = {"id": 9001, "node_id": "IC_x", "issue_url": f"https://{API}/issues/7", "user": {"login": "acme-bot"},
          "body": "Ciao", "created_at": "2026-10-10T10:00:00Z", "updated_at": "2026-10-10T10:00:00Z"}
    world["gh_routes"](f"POST {API}/issues/7/comments", rec(201, cm))
    world["gh_routes"](f"PATCH {API}/issues/comments/9001", rec(200, cm))
    world["gh_routes"](f"DELETE {API}/issues/comments/9001", lambda r: httpx.Response(404))
    assert _run(prov.create_comment(cred, repo, 7, "Ciao")).remote_id == "9001"
    assert _run(prov.update_comment(cred, repo, "9001", "Ciao!")).remote_id == "9001"
    _run(prov.delete_comment(cred, repo, "9001"))                     # already gone: fine
    world["gh_routes"](f"PATCH {API}/issues/7", lambda r: httpx.Response(422, json={"message": "Validation"}))
    with pytest.raises(ProviderError) as e:
        _run(prov.update_issue(cred, repo, 7, {"title": ""}))
    assert e.value.code == "rejected"
    with pytest.raises(ProviderError) as e:
        _run(prov.update_comment(cred, repo, "IC_kw", "x"))
    assert e.value.code == "bad_ref"


# ── engine ───────────────────────────────────────────────────────────────────

@pytest.fixture
def out(world, fake, monkeypatch):
    monkeypatch.setattr(engine, "MIN_GAP_S", 0.0)
    world["trackers"][0]["state"] = {"cursors": {"issues_since": "2026-10-10T00:00:00Z"}, "etags": {},
                                     "imported_at": "2026-10-10T09:00:00Z"}
    box = {"done": [], "fail": [], "rows": []}

    def claim(req):
        world["mem0"].append((req.method, req.url.path, req.content.decode()))
        rows, box["rows"] = box["rows"], []
        return httpx.Response(200, json={"rows": rows})

    def done_or_fail(req):
        world["mem0"].append((req.method, req.url.path, req.content.decode()))
        oid = int(req.url.path.split("/")[-2])
        d = json.loads(req.content)
        (box["done"] if req.url.path.endswith("/done") else box["fail"]).append((oid, d))
        return httpx.Response(200, json={"ok": True})
    fake.routes["POST mem0/v1/internal/tickets/sync/outbox/claim"] = claim
    for i in range(1, 30):
        fake.routes[f"POST mem0/v1/internal/tickets/sync/outbox/{i}/done"] = done_or_fail
        fake.routes[f"POST mem0/v1/internal/tickets/sync/outbox/{i}/fail"] = done_or_fail
    return box


def _row(oid, op, *, remote=True, attempts=1, comment=None, fields=None, **ticket):
    t = {"id": TID, "project_id": PID, "space_id": WS, "key": "ACME-3", "title": "Crash (Android)",
         "body": "Corpo", "status": "todo", "status_category": "unstarted", "labels": ["bug"],
         "assignee": "bob", **ticket}
    return {"id": oid, "op": op, "ticket_id": TID, "attempts": attempts, "fields": fields or {},
            "ticket": t, "trackers": [{"ref": REPO, "meta": {}}], "assignee_logins": {"github": "octobob"},
            "remote": ({"provider": "github", "repo_key": RK, "remote_id": "I_3", "number": 3,
                        "synced": {"title": "Crash", "body": "Corpo", "status_category": "unstarted",
                                   "labels": ["bug"], "assignee": "bob"}} if remote else None),
            "comment": comment}


def test_update_pushes_only_changed_fields(world, out):
    sent = []
    world["gh_routes"](f"PATCH {API}/issues/3", lambda r: (sent.append(json.loads(r.content)),
                                                          httpx.Response(200, json=_issue(3)))[1])
    out["rows"] = [_row(1, "update_issue")]
    _run(engine.run_outbox(world["trackers"]))
    assert sent == [{"title": "Crash (Android)"}]
    oid, d = out["done"][0]
    assert oid == 1 and d["fields"] == ["title"] and d["issue"]["number"] == 3
    assert d["provider"] == "github" and d["repo_key"] == RK and d["space_id"] == WS
    # nothing changed after all: done without a call
    out["rows"] = [_row(2, "update_issue", title="Crash")]
    _run(engine.run_outbox(world["trackers"]))
    assert len(sent) == 1 and out["done"][-1] == (2, {"provider": "github", "repo_key": RK, "space_id": WS})
    assert all(TOKEN not in body for _m, _p, body in world["mem0"])


def test_create_issue_with_marker_and_no_duplicate_after_unknown_outcome(world, out):
    posted = []
    world["gh_routes"](f"POST {API}/issues", lambda r: (posted.append(json.loads(r.content)),
                                                       httpx.Response(201, json=_issue(12)))[1])
    out["rows"] = [_row(1, "create_issue", remote=False, fields={"link_ref": REPO, "explicit": True})]
    _run(engine.run_outbox(world["trackers"]))
    assert posted == [{"title": "Crash (Android)", "body": "Corpo\n\n" + rules.marker(TID),
                       "labels": ["bug"], "assignees": ["octobob"]}]
    assert out["done"][0][1]["issue"]["number"] == 12
    # a second attempt (the first timed out): found by its marker, not created again
    found = _issue(13)
    found["body"] = "Corpo\n\n" + rules.marker(TID)
    world["gh_routes"](f"GET {API}/issues", lambda r: httpx.Response(200, json=[_issue(11), found]))
    out["rows"] = [_row(2, "create_issue", remote=False, attempts=2, fields={"link_ref": REPO})]
    _run(engine.run_outbox(world["trackers"]))
    assert len(posted) == 1 and out["done"][-1][1]["issue"]["number"] == 13


def test_comments_attributed_unless_the_account_wrote_them(world, out):
    bodies = []
    cm = {"id": 9001, "issue_url": f"https://{API}/issues/3", "user": {"login": "acme-bot"}, "body": "x",
          "created_at": "2026-10-10T10:00:00Z", "updated_at": "2026-10-10T10:00:00Z"}
    world["gh_routes"](f"POST {API}/issues/3/comments", lambda r: (bodies.append(json.loads(r.content)["body"]),
                                                                  httpx.Response(201, json=cm))[1])
    alice = {"id": "tc_1", "body": "Riproduco.", "author": "alice", "author_name": "Alice",
             "origin": "native", "remote_id": None, "author_logins": {}}
    bot = {**alice, "id": "tc_2", "author_logins": {"github": "acme-bot"}}
    out["rows"] = [_row(1, "create_comment", comment=alice), _row(2, "create_comment", comment=bot),
                   _row(3, "create_comment", comment={**alice, "remote_id": "77"}),
                   _row(4, "create_comment", comment=None)]
    _run(engine.run_outbox(world["trackers"]))
    assert bodies == ["**Alice** (via ERI Brain):\n\nRiproduco.", "Riproduco."]
    assert [o for o, _d in out["done"]] == [1, 2, 3, 4]
    assert out["done"][0][1]["comment"]["remote_id"] == "9001"


@pytest.mark.parametrize("row,change,code,final,count", [
    (lambda: _row(1, "create_comment", remote=False, comment={"id": "tc_1", "body": "x"}), {}, "waiting_issue", False, False),
    (lambda: _row(1, "update_issue"), {"state": {"imported_at": None}}, "not_imported", False, False),
    (lambda: _row(1, "update_issue"), {"meta": {"provider": "github", "connection_id": CID,
                                                "direction": "inbound_only"}}, "inbound_only", True, True),
    (lambda: _row(1, "update_issue"), {"mirrors": [REPO]}, "tracker_on_mirror", False, False),
    (lambda: {**_row(1, "update_issue"), "ticket": None}, {}, "ticket_gone", True, True),
    # a stranger's issue is never edited on the forge (eri-brain-api does not queue it; this is the second wall)
    (lambda: _row(1, "update_issue", trust="external", origin="github"), {}, "external_origin", True, True),
    (lambda: _row(1, "update_comment", trust="external", origin="github", comment={"id": "tc_1", "body": "x"}),
     {}, "external_origin", True, True)])
def test_waits_and_final_failures(world, out, row, change, code, final, count):
    world["trackers"][0].update(change)
    out["rows"] = [row()]
    _run(engine.run_outbox(world["trackers"]))
    assert world["gh"] == []
    (_oid, d), = out["fail"]
    assert (d["code"], d["final"], d["count"]) == (code, final, count)


def test_provider_errors(world, out):
    world["gh_routes"](f"PATCH {API}/issues/3", lambda r: httpx.Response(429, headers={"Retry-After": "120"}))
    out["rows"] = [_row(1, "update_issue"), _row(2, "update_issue")]
    _run(engine.run_outbox(world["trackers"]))
    assert [(d["code"], d["count"]) for _o, d in out["fail"]] == [("rate_limited", False), ("rate_limited", False)]
    assert len(world["gh"]) == 1                                         # the second waited, no call
    engine.reset()
    out["fail"].clear()
    world["gh_routes"](f"PATCH {API}/issues/3", lambda r: httpx.Response(422, json={}))
    out["rows"] = [_row(3, "update_issue")]
    _run(engine.run_outbox(world["trackers"]))
    assert out["fail"][0][1]["code"] == "rejected" and out["fail"][0][1]["final"] is True
    world["gh_routes"](f"PATCH {API}/issues/3", lambda r: httpx.Response(502))
    out["rows"] = [_row(4, "update_issue", attempts=3)]
    _run(engine.run_outbox(world["trackers"]))
    d = out["fail"][-1][1]
    assert d["code"] == "upstream" and d["count"] is True and d["retry_in"] == 240


def test_pacing_and_budget(world, out, monkeypatch):
    monkeypatch.setattr(engine, "MIN_GAP_S", 1.0)
    monkeypatch.setenv("TICKETS_SYNC_MAX_WRITES_H", "2")
    slept = []

    async def fake_sleep(s):
        slept.append(s)
    monkeypatch.setattr(engine, "_sleep", fake_sleep)
    world["gh_routes"](f"PATCH {API}/issues/3", lambda r: httpx.Response(200, json=_issue(3)))
    out["rows"] = [_row(1, "update_issue"), _row(2, "update_issue"), _row(3, "update_issue")]
    _run(engine.run_outbox(world["trackers"]))
    assert len(slept) == 1 and 0 < slept[0] <= 1.0                      # the second write waited
    assert [o for o, _d in out["done"]] == [1, 2]
    assert out["fail"][0][1]["code"] == "write_budget" and out["fail"][0][1]["count"] is False


def test_preview_tells_private_and_settings(client, world):
    world["gh_routes"]("GET api.github.test/repos/acme-care/app",
                       lambda r: httpx.Response(200, json={"private": True, "permissions": {"push": True}}))
    world["gh_routes"](f"GET {API}/issues", lambda r: httpx.Response(200, json=[]))
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/tracker/preview",
                   headers={"Authorization": "Bearer sbmcp_alice", "X-Brain-Space": WS}).json()
    assert d["private"] is True and d["can_write"] is True and d["export"] == "ask" and d["direction"] == "two_way"
