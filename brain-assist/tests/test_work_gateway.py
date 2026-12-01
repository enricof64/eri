# SPDX-License-Identifier: AGPL-3.0-only
"""The apps' door to tickets, «my work», documents, links and held comments
(SPEC §77, the Lavoro shell): forwarded to mem0-api AS the person, like the
spaces routes of §56.4. Fictional people: erin and cleo."""
import json

import httpx

from conftest import bearer

WS = "ws_01JAAAAAAAAAAAAAAAAAAAAAAA"
PR = "pr_01JAAAAAAAAAAAAAAAAAAAAAA1"


def _people(fake):
    fake.add_token("sbmcp_erin", "erin+family", ["erin", "family"])
    fake.add_token("sbmcp_cleo", "cleo+family", ["cleo", "family"])


def _who(req: httpx.Request) -> str:
    return {"Bearer sbmcp_erin": "erin", "Bearer sbmcp_cleo": "cleo"}.get(
        req.headers.get("authorization", ""), "?")


def test_my_work_goes_with_each_persons_own_token(client, fake):
    _people(fake)
    seen = []

    def work(req):
        seen.append(req)
        return httpx.Response(200, json={"spaces": [{"id": WS}] if _who(req) == "erin" else []})
    fake.routes["GET mem0/v1/me/work"] = work
    assert client.get("/v1/app/me/work", headers=bearer("sbmcp_erin")).json() == {"spaces": [{"id": WS}]}
    assert client.get("/v1/app/me/work", headers=bearer("sbmcp_cleo")).json() == {"spaces": []}
    assert [r.headers["authorization"] for r in seen] == ["Bearer sbmcp_erin", "Bearer sbmcp_cleo"]
    assert all("x-brain-space" not in r.headers for r in seen)


def test_ticket_list_forwards_only_documented_filters(client, fake):
    _people(fake)
    seen = []

    def lst(req):
        seen.append(dict(req.url.params))
        return httpx.Response(200, json={"tickets": [], "next_cursor": None})
    fake.routes[f"GET mem0/v1/spaces/{WS}/tickets"] = lst
    r = client.get(f"/v1/app/spaces/{WS}/tickets", headers=bearer("sbmcp_erin"),
                   params={"assignee": "me", "open": "true", "user_id": "cleo", "as_user": "cleo"})
    assert r.status_code == 200
    assert seen == [{"assignee": "me", "open": "true"}]     # never as_user / user_id


def test_create_edit_comment_transition(client, fake):
    _people(fake)
    seen = []

    def rec(status):
        def h(req):
            seen.append((req.method, req.url.path, json.loads(req.content or b"null"),
                         req.headers.get("idempotency-key"), req.headers.get("if-match")))
            return httpx.Response(status, json={"id": "tk_1", "key": "ACME-1", "version": 2})
        return h
    fake.routes[f"POST mem0/v1/spaces/{WS}/projects/{PR}/tickets"] = rec(201)
    fake.routes[f"PATCH mem0/v1/spaces/{WS}/tickets/ACME-1"] = rec(200)
    fake.routes[f"POST mem0/v1/spaces/{WS}/tickets/ACME-1/comments"] = rec(201)
    fake.routes[f"POST mem0/v1/spaces/{WS}/tickets/ACME-1/transition"] = rec(200)
    h = bearer("sbmcp_erin")
    assert client.post(f"/v1/app/spaces/{WS}/projects/{PR}/tickets", json={"title": "Login lento"},
                       headers={**h, "Idempotency-Key": "app-123"}).status_code == 201
    assert client.patch(f"/v1/app/spaces/{WS}/tickets/ACME-1", json={"title": "x", "version": 1},
                        headers={**h, "If-Match": "1"}).status_code == 200
    assert client.post(f"/v1/app/spaces/{WS}/tickets/ACME-1/comments", json={"body": "ok"},
                       headers=h).status_code == 201
    assert client.post(f"/v1/app/spaces/{WS}/tickets/ACME-1/transition", json={"status": "done"},
                       headers=h).status_code == 200
    assert seen == [
        ("POST", f"/v1/spaces/{WS}/projects/{PR}/tickets", {"title": "Login lento"}, "app-123", None),
        ("PATCH", f"/v1/spaces/{WS}/tickets/ACME-1", {"title": "x", "version": 1}, None, "1"),
        ("POST", f"/v1/spaces/{WS}/tickets/ACME-1/comments", {"body": "ok"}, None, None),
        ("POST", f"/v1/spaces/{WS}/tickets/ACME-1/transition", {"status": "done"}, None, None),
    ]


def test_conflict_keeps_code_and_a_bad_header_is_dropped(client, fake):
    _people(fake)
    got = []

    def patch(req):
        got.append(req.headers.get("if-match"))
        return httpx.Response(409, json={"detail": {"code": "tickets.conflict", "message": "stale"}},
                              headers={"X-Error-Code": "tickets.conflict"})
    fake.routes[f"PATCH mem0/v1/spaces/{WS}/tickets/ACME-1"] = patch
    r = client.patch(f"/v1/app/spaces/{WS}/tickets/ACME-1", json={"version": 1},
                     headers={**bearer("sbmcp_erin"), "If-Match": "1\r\nX-Evil: 1"})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "tickets.conflict"
    assert got == [None]


def test_second_person_gets_their_own_refusal(client, fake):
    _people(fake)
    fake.routes[f"GET mem0/v1/spaces/{WS}/tickets/ACME-1"] = lambda req: (
        httpx.Response(200, json={"id": "tk_1"}) if _who(req) == "erin" else
        httpx.Response(404, json={"detail": "space not found"}, headers={"X-Error-Code": "space.not_found"}))
    assert client.get(f"/v1/app/spaces/{WS}/tickets/ACME-1", headers=bearer("sbmcp_erin")).status_code == 200
    r = client.get(f"/v1/app/spaces/{WS}/tickets/ACME-1", headers=bearer("sbmcp_cleo"))
    assert r.status_code == 404 and r.json()["error"]["code"] == "space.not_found"


def test_docs_links_and_held_comments(client, fake):
    _people(fake)
    paths = []

    def ok(req):
        paths.append((req.method, req.url.path, dict(req.url.params)))
        return httpx.Response(200, json={"ok": True})
    for k in (f"GET mem0/v1/spaces/{WS}/projects/{PR}/docs", f"GET mem0/v1/spaces/{WS}/projects/{PR}/links",
              f"DELETE mem0/v1/spaces/{WS}/projects/{PR}/links", f"GET mem0/v1/spaces/{WS}/sync/held",
              f"POST mem0/v1/spaces/{WS}/sync/comments/tc_1/publish"):
        fake.routes[k] = ok
    h = bearer("sbmcp_erin")
    client.get(f"/v1/app/spaces/{WS}/projects/{PR}/docs", headers=h, params={"kind": "decision"})
    client.get(f"/v1/app/spaces/{WS}/projects/{PR}/links", headers=h)
    client.delete(f"/v1/app/spaces/{WS}/projects/{PR}/links", headers=h,
                  params={"kind": "note_folder", "ref": "Lavoro/Acme"})
    client.get(f"/v1/app/spaces/{WS}/sync/held", headers=h)
    client.post(f"/v1/app/spaces/{WS}/sync/comments/tc_1/publish", headers=h)
    assert paths == [
        ("GET", f"/v1/spaces/{WS}/projects/{PR}/docs", {"kind": "decision"}),
        ("GET", f"/v1/spaces/{WS}/projects/{PR}/links", {}),
        ("DELETE", f"/v1/spaces/{WS}/projects/{PR}/links", {"kind": "note_folder", "ref": "Lavoro/Acme"}),
        ("GET", f"/v1/spaces/{WS}/sync/held", {}),
        ("POST", f"/v1/spaces/{WS}/sync/comments/tc_1/publish", {}),
    ]


def test_refs_cannot_escape(client, fake):
    _people(fake)
    r = client.get(f"/v1/app/spaces/{WS}/tickets/..%2F..%2Fadmin", headers=bearer("sbmcp_erin"))
    assert r.status_code == 404
    assert not any("admin" in c.url.path for c in fake.calls if c.url.host == "mem0")


def test_no_bearer_no_forward(client, fake):
    assert client.get("/v1/app/me/work").status_code == 401
    assert not any(c.url.path == "/v1/me/work" for c in fake.calls)


def test_goals_go_upstream_as_the_person(client, fake):
    """SPEC §106.1: the project's goals, forwarded as they are."""
    _people(fake)
    seen = []

    def rec(status, payload):
        def h(req):
            seen.append((req.method, req.url.path, json.loads(req.content or b"null"),
                         req.headers.get("authorization")))
            return httpx.Response(status, json=payload)
        return h
    base = f"mem0/v1/spaces/{WS}/projects/{PR}/goals"
    goal = {"id": "tg_01JAAAAAAAAAAAAAAAAAAAAAAA", "title": "Beta pubblica", "progress": {"done": 1, "total": 3}}
    fake.routes[f"GET {base}"] = rec(200, {"goals": [goal], "can_edit": True})
    fake.routes[f"POST {base}"] = rec(201, goal)
    fake.routes[f"PATCH {base}/{goal['id']}"] = rec(200, {**goal, "status": "done"})
    fake.routes[f"DELETE {base}/{goal['id']}"] = rec(200, {"status": "deleted", "id": goal["id"]})
    h = bearer("sbmcp_erin")
    app = f"/v1/app/spaces/{WS}/projects/{PR}/goals"
    assert client.get(app, headers=h).json()["goals"][0]["progress"] == {"done": 1, "total": 3}
    assert client.post(app, json={"title": "Beta pubblica"}, headers=h).status_code == 201
    assert client.patch(f"{app}/{goal['id']}", json={"status": "done"}, headers=h).json()["status"] == "done"
    assert client.delete(f"{app}/{goal['id']}", headers=h).status_code == 200
    assert [s[0] for s in seen] == ["GET", "POST", "PATCH", "DELETE"]
    assert seen[1][2] == {"title": "Beta pubblica"} and seen[2][2] == {"status": "done"}
    assert all(s[3] == "Bearer sbmcp_erin" for s in seen)


def test_board_and_move_go_through_the_persons_token(client, fake):
    """SPEC §778.3: only the documented board filters are forwarded; a move carries its body."""
    _people(fake)
    seen = []

    def board(req):
        seen.append((req.method, dict(req.url.params), req.headers["authorization"]))
        return httpx.Response(200, json={"scope": "project", "columns": [], "cards": []})

    def move(req):
        seen.append((req.method, json.loads(req.content), req.headers["authorization"]))
        return httpx.Response(200, json={"rank": "V", "rewrites": {}})
    fake.routes[f"GET mem0/v1/spaces/{WS}/projects/{PR}/board"] = board
    fake.routes[f"POST mem0/v1/spaces/{WS}/tickets/ACME-1/move"] = move
    h = bearer("sbmcp_erin")
    assert client.get(f"/v1/app/spaces/{WS}/projects/{PR}/board", headers=h,
                      params={"since": "2026-11-30T10:00:00+00:00", "assignee": "me", "as_user": "cleo"}
                      ).status_code == 200
    assert client.post(f"/v1/app/spaces/{WS}/tickets/ACME-1/move",
                       json={"status": "done", "before": "ACME-2"}, headers=h).status_code == 200
    assert seen == [("GET", {"since": "2026-11-30T10:00:00+00:00", "assignee": "me"}, "Bearer sbmcp_erin"),
                    ("POST", {"status": "done", "before": "ACME-2"}, "Bearer sbmcp_erin")]
