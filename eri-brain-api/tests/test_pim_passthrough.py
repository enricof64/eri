# SPDX-License-Identifier: MPL-2.0
"""/v1/pim/{...}: the direct pass-through to eri-pim (flag PIM_API, signed actor, auth like /v1/crm). Invented data only."""
import json
import time
import types
import urllib.parse

import httpx
import pytest

import conftest  # noqa: F401
from conftest import CALLERS
from brain_api import pim_client
from brain_core.auth import actorsig

SECRET = "passthrough-test-secret-0123456789abcdef"  # gitleaks:allow
REAL_ASYNC = httpx.AsyncClient


class Stand:
    def __init__(self):
        self.seen = []
        self.reply = lambda req: httpx.Response(200, json={"ok": True})

    def __call__(self, request):
        h = request.headers
        raw_path = request.url.raw_path.split(b"?", 1)[0].decode("ascii")
        code, raw = actorsig.verify(SECRET, request.method, raw_path, h.get(actorsig.H_REQUEST_ID, ""), h.get(actorsig.H_ACTOR, ""),
                                    h.get(actorsig.H_TS, ""), h.get(actorsig.H_SIG, ""), int(time.time()))
        assert code == "ok"
        self.seen.append({"method": request.method, "path": urllib.parse.unquote(raw_path), "raw_path": raw_path,
                          "query": dict(request.url.params), "body": json.loads(request.content) if request.content else None,
                          "actor": json.loads(raw)})
        return self.reply(request)


@pytest.fixture
def pim(monkeypatch):
    stand = Stand()
    shim = types.SimpleNamespace(URL=httpx.URL, HTTPError=httpx.HTTPError, Response=httpx.Response,
                                 AsyncClient=lambda **kw: REAL_ASYNC(transport=httpx.MockTransport(stand), **kw))
    monkeypatch.setattr(pim_client, "httpx", shim)
    monkeypatch.setenv("PIM_API", "on")
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", SECRET)
    monkeypatch.setenv("ERI_PIM_URL", "http://pim.test:8800")
    return stand


def test_flag_off_is_the_default_and_nothing_leaves(client, monkeypatch, pim):
    monkeypatch.delenv("PIM_API")
    r = client.get("/v1/pim/people/7/heatmap", headers=CALLERS["bob-token"])
    assert r.status_code == 404 and r.json()["detail"] == "pim.api_off"
    assert pim.seen == []


def test_heatmap_goes_through_signed_with_the_resolved_user(client, pim):
    pim.reply = lambda req: httpx.Response(200, json={"days": [{"date": "2026-01-02", "count": 2}], "summary": {"streak": 1}})
    r = client.get("/v1/pim/people/7/heatmap?year=2026&kind=call", headers=CALLERS["bob-token"])
    assert r.status_code == 200 and r.json()["summary"] == {"streak": 1}
    (s,) = pim.seen
    assert (s["method"], s["path"]) == ("GET", "/v1/pim/people/7/heatmap")
    assert s["query"] == {"year": "2026", "kind": "call", "user_id": "bob"}
    assert s["actor"]["user_id"] == "bob"


@pytest.mark.parametrize("method,path", [
    ("POST", "/v1/pim/relations"), ("PATCH", "/v1/pim/relations/3"), ("DELETE", "/v1/pim/relations/3"),
    ("GET", "/v1/pim/people/7/tree"), ("POST", "/v1/pim/people/7/interactions"),
    ("PATCH", "/v1/pim/interactions/9"), ("POST", "/v1/pim/people/7/commitments"), ("GET", "/v1/pim/commitments"),
    ("POST", "/v1/pim/people/merge"), ("POST", "/v1/pim/people/7/self"), ("DELETE", "/v1/pim/people/7/self"),
    ("GET", "/v1/pim/note-review"), ("GET", "/v1/pim/note-review/notes"),
    ("POST", "/v1/pim/note-review"), ("POST", "/v1/pim/import-review/dismiss")])
def test_every_method_reaches_the_service(client, pim, method, path):
    kw = {"json": {"summary": "coffee"}} if method in ("POST", "PATCH") else {}
    r = client.request(method, path, headers=CALLERS["bob-token"], **kw)
    assert r.status_code == 200
    (s,) = pim.seen
    assert (s["method"], s["path"]) == (method, path)
    if kw:
        assert s["body"] == {"summary": "coffee"}   # no user_id invented in a body that had none


def test_the_service_answer_is_passed_through_status_and_error_code(client, pim):
    pim.reply = lambda req: httpx.Response(409, json={"detail": "relation exists"}, headers={"X-Error-Code": "pim.relation_exists"})
    r = client.post("/v1/pim/relations", json={"person_id": 1, "other_id": 2, "type": "sibling"}, headers=CALLERS["bob-token"])
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "pim.relation_exists"
    pim.reply = lambda req: httpx.Response(404, json={"detail": "pim.disabled"})
    r = client.get("/v1/pim/relations", headers=CALLERS["bob-token"])
    assert r.status_code == 503   # a service with its flag off is a fault of the setup, as for /v1/crm


def test_user_id_is_guarded_like_crm(client, pim):
    r = client.get("/v1/pim/commitments?user_id=alice", headers=CALLERS["bob-token"])
    assert r.status_code == 403 and pim.seen == []
    r = client.post("/v1/pim/relations", json={"user_id": "alice"}, headers=CALLERS["bob-token"])
    assert r.status_code == 403 and pim.seen == []
    r = client.get("/v1/pim/commitments?user_id=alice", headers=CALLERS["alice-token"])
    assert r.status_code == 200 and pim.seen[0]["query"]["user_id"] == "alice"


def test_no_token_is_refused_and_nothing_leaves(client, pim):
    r = client.get("/v1/pim/people/7/heatmap", headers=CALLERS["no-token"])
    assert r.status_code in (401, 403) and pim.seen == []


def test_only_the_documented_surface_is_proxied(client, pim):
    for p in ("/v1/pim/export.zip", "/v1/pim/unknown/1", "/v1/pim/people/%2e%2e/tree", "/v1/pim/"):
        assert client.get(p, headers=CALLERS["service-all"]).status_code in (404, 405), p
    assert pim.seen == []


def test_a_segment_is_encoded_and_a_down_service_says_502(client, pim):
    client.get("/v1/pim/people/a%20b/tree", headers=CALLERS["bob-token"])
    assert pim.seen[0]["raw_path"] == "/v1/pim/people/a%20b/tree"
    def down(req):
        raise httpx.ConnectError("no")
    pim.reply = down
    assert client.get("/v1/pim/commitments", headers=CALLERS["bob-token"]).status_code == 502


def test_a_persons_sync_links_go_through_and_the_runner_port_does_not(client, pim):
    pim.reply = lambda req: httpx.Response(200, json={"links": []})
    r = client.get("/v1/pim/sync/links", headers=CALLERS["bob-token"])
    assert r.status_code == 200 and r.json() == {"links": []}
    (s,) = pim.seen
    assert (s["method"], s["path"], s["query"]) == ("GET", "/v1/pim/sync/links", {"user_id": "bob"})
    r = client.patch("/v1/pim/sync/links/lnk-1", headers=CALLERS["bob-token"], json={"direction": "read"})
    assert r.status_code == 200 and pim.seen[-1]["body"] == {"direction": "read"}
    n = len(pim.seen)
    for path in ("/v1/pim/sync/runner/links", "/v1/pim/sync/runner/lnk-1/state", "/v1/pim/sync", "/v1/pim/sync/state"):
        assert client.get(path, headers=CALLERS["bob-token"]).status_code == 404, path
    assert len(pim.seen) == n, "a runner path never leaves the process"


def test_the_dashboards_own_session_reaches_the_person_only_routes_and_a_token_does_not(client, pim):
    """eri-pim's `person()` refuses a service, an impersonation and the `mcp-token` / `service-token` kinds: the sync links are for
    the signed-in person (what the dashboard is), so what the stand receives for that session must not be one of those."""
    refused_via = {"mcp-token", "impersonation", "service-token"}
    r = client.get("/v1/pim/sync/links", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200
    a = pim.seen[-1]["actor"]
    assert a["user_id"] == "bob" and a["via"] == "oidc", a
    assert a["service"] is False and not a["impersonator"] and a["via"] not in refused_via, a
    # a personal token is an agent's credential: it arrives as `mcp-token`, which eri-pim refuses for these routes
    client.get("/v1/pim/sync/links", headers=CALLERS["bob-token"])
    assert pim.seen[-1]["actor"]["via"] == "mcp-token"


def test_a_people_merge_reaches_the_service_with_the_resolved_user_and_its_error_codes_come_back(client, pim):
    body = {"winner_id": 7, "loser_id": 9, "confirm": True, "user_id": "bob"}
    pim.reply = lambda req: httpx.Response(200, json={"dry_run": False, "merged": True, "winner_id": 7, "loser_id": 9})
    r = client.post("/v1/pim/people/merge", headers=CALLERS["bob-token"], json=body)
    assert r.status_code == 200 and r.json()["merged"] is True
    (s,) = pim.seen
    assert (s["method"], s["path"]) == ("POST", "/v1/pim/people/merge")
    assert s["body"] == body and s["query"] == {"user_id": "bob"}
    # an agent token is refused by the service (a person's act); its answer comes back untouched
    pim.reply = lambda req: httpx.Response(403, json={"detail": "pim.person_required"})
    r = client.post("/v1/pim/people/merge", headers=CALLERS["bob-token"], json={"winner_id": 7, "loser_id": 9})
    assert r.status_code == 403 and r.json()["detail"] == "pim.person_required"


def test_an_rsvp_reaches_the_service_as_the_signed_in_person_and_a_token_arrives_as_an_agent(client, pim):
    """`POST /v1/pim/sched/rsvp` is a person's act (eri-pim answers 403 to an agent or a service): the dashboard/app session must
    arrive as a person, a personal token as `mcp-token`; the body's user_id is the resolved one, never one typed for somebody else."""
    pim.reply = lambda req: httpx.Response(200, json={"answer": "dry_run", "reason": ""})
    body = {"uid": "evt-1@example.org", "partstat": "ACCEPTED", "user_id": "bob"}
    n = len(pim.seen)
    assert client.post("/v1/pim/sched/rsvp", headers=CALLERS["oidc-bob"], json={**body, "user_id": "alice"}).status_code == 403
    assert len(pim.seen) == n, "answering for somebody else never leaves the process"
    r = client.post("/v1/pim/sched/rsvp", headers=CALLERS["oidc-bob"], json=body)
    assert r.status_code == 200 and r.json()["answer"] == "dry_run"
    s = pim.seen[-1]
    assert (s["method"], s["path"], s["query"]) == ("POST", "/v1/pim/sched/rsvp", {"user_id": "bob"})
    assert s["body"]["user_id"] == "bob" and s["body"]["partstat"] == "ACCEPTED"
    assert s["actor"]["via"] == "oidc" and s["actor"]["service"] is False
    client.post("/v1/pim/sched/rsvp", headers=CALLERS["bob-token"], json=body)
    assert pim.seen[-1]["actor"]["via"] == "mcp-token"
    pim.reply = lambda req: httpx.Response(403, json={"detail": "pim.person_required"})
    r = client.post("/v1/pim/sched/rsvp", headers=CALLERS["bob-token"], json=body)
    assert r.status_code == 403 and r.json()["detail"] == "pim.person_required"


def test_the_mail_handoff_never_goes_through_a_persons_session(client, pim):
    """`/v1/pim/sched/inbound` takes a service credential only (the mail service signs its own service actor straight to eri-pim,
    like the sync runner): through the Brain it is a 404 that never leaves the process, whoever asks."""
    n = len(pim.seen)
    for h in (CALLERS["oidc-bob"], CALLERS["bob-token"]):
        r = client.post("/v1/pim/sched/inbound", headers=h,
                        json={"user_id": "bob", "sender": "org@example.test", "ics": "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"})
        assert r.status_code == 404, h
    assert len(pim.seen) == n


def test_the_note_review_routes_are_proxied_with_the_resolved_user_and_nothing_else_under_them(client, pim):
    r = client.post("/v1/pim/note-review", headers=CALLERS["bob-token"],
                    json={"action": "confirm", "all": True, "dry_run": True, "user_id": "bob"})
    assert r.status_code == 200
    (s,) = pim.seen
    assert (s["method"], s["path"], s["actor"]["user_id"]) == ("POST", "/v1/pim/note-review", "bob")
    assert s["body"] == {"action": "confirm", "all": True, "dry_run": True, "user_id": "bob"}
    # another person's notes are not reachable by naming them
    pim.seen.clear()
    r = client.post("/v1/pim/note-review", headers=CALLERS["bob-token"], json={"action": "confirm", "all": True, "user_id": "alice"})
    assert r.status_code == 403 and pim.seen == []
    for p in ("/v1/pim/note-review//notes", "/v1/pim/import-reviews"):
        assert client.get(p, headers=CALLERS["service-all"]).status_code in (404, 405), p
    assert pim.seen == []


def test_the_service_refusal_for_an_agent_is_passed_through(client, pim):
    pim.reply = lambda req: httpx.Response(403, json={"detail": "pim.person_required"})
    r = client.post("/v1/pim/note-review", headers=CALLERS["bob-token"], json={"action": "confirm", "all": True})
    assert r.status_code == 403 and r.json()["detail"] == "pim.person_required"
