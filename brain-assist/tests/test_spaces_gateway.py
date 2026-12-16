# SPDX-License-Identifier: MPL-2.0
"""The apps' spaces routes (SPEC §56.4): forwarded to eri-brain-api AS the person.

Fictional people: erin and cleo (conftest's registry). The fake eri-brain-api
answers per bearer token, so a test can see that each person reaches eri-brain-api
with their own credential and nothing else.
"""
import json

import httpx

from conftest import bearer

WS = "ws_01JAAAAAAAAAAAAAAAAAAAAAAA"


def _people(fake):
    fake.add_token("sbmcp_erin", "erin+family", ["erin", "family"])
    fake.add_token("sbmcp_cleo", "cleo+family", ["cleo", "family"])


def _route(fake, key, fn):
    fake.routes[key] = fn


def _who(req: httpx.Request) -> str:
    return {"Bearer sbmcp_erin": "erin", "Bearer sbmcp_cleo": "cleo"}.get(
        req.headers.get("authorization", ""), "?")


def test_list_forwards_the_persons_own_token_and_nothing_else(client, fake):
    _people(fake)
    seen = []

    def spaces(req):
        seen.append(req)
        who = _who(req)
        rows = [{"id": f"personal:{who}", "kind": "personal", "name": "Personale"}]
        if who == "erin":
            rows.append({"id": WS, "kind": "work", "name": "Lavoro", "role": "owner"})
        return httpx.Response(200, json={"spaces": rows, "default_space": f"personal:{who}",
                                         "enabled": True})
    _route(fake, "GET mem0/v1/spaces", spaces)
    h = {**bearer("sbmcp_erin"), "X-Brain-Space": WS}
    r = client.get("/v1/app/spaces", headers=h)
    assert r.status_code == 200
    assert [s["id"] for s in r.json()["spaces"]] == ["personal:erin", WS]
    up = seen[-1]
    assert up.headers["authorization"] == "Bearer sbmcp_erin"
    # never the selector, never an identity header, never the service token
    assert "x-brain-space" not in up.headers
    assert not any(k.lower().startswith("x-forwarded") for k in up.headers)
    # a second person gets their own answer, through their own token
    r = client.get("/v1/app/spaces", headers=bearer("sbmcp_cleo"))
    assert [s["id"] for s in r.json()["spaces"]] == ["personal:cleo"]
    assert seen[-1].headers["authorization"] == "Bearer sbmcp_cleo"


def test_errors_keep_status_and_code(client, fake):
    _people(fake)
    _route(fake, f"GET mem0/v1/spaces/{WS}/members", lambda req: httpx.Response(
        404 if _who(req) == "cleo" else 200,
        json={"detail": "space not found"} if _who(req) == "cleo" else {"members": []},
        headers={"X-Error-Code": "space.not_found"} if _who(req) == "cleo" else {}))
    r = client.get(f"/v1/app/spaces/{WS}/members", headers=bearer("sbmcp_cleo"))
    assert r.status_code == 404
    assert r.headers["X-Error-Code"] == "space.not_found"
    assert r.json() == {"error": {"code": "space.not_found", "message": "space not found"}}
    assert client.get(f"/v1/app/spaces/{WS}/members",
                      headers=bearer("sbmcp_erin")).json() == {"members": []}
    _route(fake, "POST mem0/v1/spaces", lambda req: httpx.Response(503, json={"detail": "db"}))
    r = client.post("/v1/app/spaces", headers=bearer("sbmcp_erin"), json={})
    assert r.status_code == 502 and r.json()["error"]["code"] == "upstream.503"


def test_writes_carry_the_body_and_the_path(client, fake):
    _people(fake)
    seen = []

    def member(req):
        seen.append((req.method, req.url.path, json.loads(req.content or b"null")))
        return httpx.Response(201 if req.method == "POST" else 200, json={"user_id": "cleo"})
    for k in (f"POST mem0/v1/spaces/{WS}/members", f"PATCH mem0/v1/spaces/{WS}/members/cleo",
              f"PUT mem0/v1/spaces/{WS}/projects/pr_1/members/cleo"):
        _route(fake, k, member)
    _route(fake, f"DELETE mem0/v1/spaces/{WS}/members/cleo", lambda req: httpx.Response(204))
    h = bearer("sbmcp_erin")
    assert client.post(f"/v1/app/spaces/{WS}/members", headers=h,
                       json={"user_id": "cleo", "code": True}).status_code == 201
    assert client.patch(f"/v1/app/spaces/{WS}/members/cleo", headers=h,
                        json={"role": "admin"}).status_code == 200
    assert client.put(f"/v1/app/spaces/{WS}/projects/pr_1/members/cleo", headers=h,
                      json={"role": "member"}).status_code == 200
    assert client.delete(f"/v1/app/spaces/{WS}/members/cleo", headers=h).status_code == 204
    assert seen == [("POST", f"/v1/spaces/{WS}/members", {"user_id": "cleo", "code": True}),
                    ("PATCH", f"/v1/spaces/{WS}/members/cleo", {"role": "admin"}),
                    ("PUT", f"/v1/spaces/{WS}/projects/pr_1/members/cleo", {"role": "member"})]
    # the body must be an object
    r = client.patch(f"/v1/app/spaces/{WS}", headers=h, content=b"[1]",
                     params={}, )
    assert r.status_code == 422


def test_ids_cannot_escape_the_spaces_api(client, fake):
    _people(fake)
    r = client.get("/v1/app/spaces/..%2Fadmin/members", headers=bearer("sbmcp_erin"))
    assert r.status_code == 404
    assert not any("/admin" in c.url.path for c in fake.calls if c.url.host == "mem0")


def test_personal_space_id_is_forwarded(client, fake):
    _people(fake)
    _route(fake, "GET mem0/v1/spaces/personal:erin", lambda req: httpx.Response(
        200, json={"id": "personal:erin", "kind": "personal"}))
    r = client.get("/v1/app/spaces/personal:erin", headers=bearer("sbmcp_erin"))
    assert r.status_code == 200 and r.json()["kind"] == "personal"


def test_admin_setting_goes_as_the_person(client, fake):
    _people(fake)
    _route(fake, "GET mem0/v1/admin/settings/spaces", lambda req: httpx.Response(
        200, json={"admin_read_all": True}) if _who(req) == "erin"
        else httpx.Response(403, json={"detail": "admin only"}, headers={"X-Error-Code": "auth.admin"}))
    assert client.get("/v1/app/admin/settings/spaces",
                      headers=bearer("sbmcp_erin")).json() == {"admin_read_all": True}
    r = client.get("/v1/app/admin/settings/spaces", headers=bearer("sbmcp_cleo"))
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "auth.admin"


def test_no_token_no_forward(client, fake):
    r = client.get("/v1/app/spaces")
    assert r.status_code == 401
    assert not any(c.url.path == "/v1/spaces" for c in fake.calls)


def test_proxied_web_identity_is_refused(client, fake, monkeypatch):
    """The dashboard reaches eri-brain-api through its own /api/ route: the gateway
    never turns a proxied identity into a service call."""
    monkeypatch.setenv("ASSIST_PROXY_SECRET", "s" * 40)
    fake.routes["GET mem0/v1/users/by-email/erin@example.org"] = lambda req: httpx.Response(
        200, json={"user_id": "erin", "scopes": ["erin"], "kind": "human"})
    r = client.get("/v1/app/spaces", headers={"X-Brain-Proxy-Secret": "s" * 40,
                                              "X-Forwarded-Email": "erin@example.org"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "spaces.bearer_only"
    assert not any(c.url.path == "/v1/spaces" for c in fake.calls)


# ── SPEC §188.3: the account pages the apps show read-only ────────────────────

def test_memory_access_is_forwarded_as_the_person(client, fake):
    _people(fake)
    seen = []
    _route(fake, "GET mem0/v1/memory-access", lambda req: (seen.append(req), httpx.Response(
        200, json={"is_admin": False, "user_id": _who(req), "scopes": [], "can_read": []}))[1])
    r = client.get("/v1/app/memory-access", headers=bearer("sbmcp_cleo"))
    assert r.status_code == 200 and r.json()["user_id"] == "cleo"
    assert seen[-1].headers["authorization"] == "Bearer sbmcp_cleo"


def test_linked_apps_lists_only_the_persons_phone_tokens(client, fake):
    _people(fake)
    seen = []

    def owned(req):
        seen.append(req.url.path)
        return httpx.Response(200, json={"user_id": "cleo", "tokens": [
            {"id": 3, "name": "app-cleo-pixel", "user_scope": "cleo", "expires_at": "2027-01-01T00:00:00"},
            {"id": 4, "name": "agent-cleo-x", "user_scope": "cleo-agents", "expires_at": None},
            {"id": 5, "name": "app-cleopatra-x", "user_scope": "cleopatra", "expires_at": None}]})
    _route(fake, "GET mem0/v1/mcp-tokens/owned/cleo", owned)
    r = client.get("/v1/app/linked-apps", headers=bearer("sbmcp_cleo"))
    assert r.status_code == 200, r.text
    assert r.json() == {"user_id": "cleo", "apps": [
        {"id": 3, "name": "app-cleo-pixel", "device": "pixel", "expires_at": "2027-01-01T00:00:00"}]}
    assert seen == ["/v1/mcp-tokens/owned/cleo"]
    _route(fake, "GET mem0/v1/mcp-tokens/owned/cleo", lambda req: httpx.Response(
        403, json={"detail": "no"}, headers={"X-Error-Code": "token.not_owner"}))
    r = client.get("/v1/app/linked-apps", headers=bearer("sbmcp_cleo"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "token.not_owner"
