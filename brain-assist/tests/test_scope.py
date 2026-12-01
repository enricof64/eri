# SPDX-License-Identifier: AGPL-3.0-only
import json

import httpx

from conftest import bearer


def _mem_search(fake):
    seen = []

    def h(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"results": [{"memory": "x", "score": 0.5}]})
    fake.routes["POST mem0/v1/memories/search/"] = h
    return seen


def test_out_of_scope_user_denied(client, fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    r = client.get("/v1/app/memories?q=casa&user_id=cleo", headers=bearer("sbmcp_e"))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "scope.denied"
    assert not any(c.url.path == "/v1/memories/search/" for c in fake.calls)


def test_shared_scope_allowed_and_forwarded(client, fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    seen = _mem_search(fake)
    r = client.get("/v1/app/memories?q=mutuo&user_id=family", headers=bearer("sbmcp_e"))
    assert r.status_code == 200
    assert seen[-1]["user_id"] == "family"


def test_default_user_is_profile_primary(client, fake):
    fake.add_token("sbmcp_c", "cleo", ["cleo", "family"])
    seen = _mem_search(fake)
    client.get("/v1/app/memories?q=lavoro", headers=bearer("sbmcp_c"))
    assert seen[-1]["user_id"] == "cleo"


def test_service_token_used_upstream_not_app_token(client, fake):
    fake.add_token("sbmcp_e", "erin", ["erin", "family"])
    _mem_search(fake)
    client.get("/v1/app/memories?q=x", headers=bearer("sbmcp_e"))
    up = [c for c in fake.calls if c.url.path == "/v1/memories/search/"][-1]
    assert up.headers["authorization"] == "Bearer svc"


def test_app_tasks_need_the_callers_own_store(client, fake):
    # no install-primary gate any more: each profile has its own store or none
    fake.add_token("sbmcp_c", "cleo", ["cleo", "family"])
    r = client.get("/v1/app/tasks", headers=bearer("sbmcp_c"))
    assert r.status_code == 503 and r.json()["error"]["code"] == "tasks.not_configured"


def test_ask_uses_primary_and_shared(client, fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    seen = []
    fake.routes["POST mem0/v1/ask"] = lambda req: (seen.append(json.loads(req.content)),
                                                   httpx.Response(200, json={"results": []}))[1]
    client.post("/v1/app/ask", json={"query": "mutuo"}, headers=bearer("sbmcp_e"))
    assert seen[-1]["user_id"] == "erin" and seen[-1]["include_shared"] is True


def test_session_not_shared_between_tokens(client, fake):
    fake.add_token("sbmcp_e", "erin", ["erin"], name="a")
    fake.add_token("sbmcp_c", "cleo", ["cleo"], name="b")
    fake.llm_reply("ciao")
    sid = client.post("/v1/assist", json={"text": "ciao"}, headers=bearer("sbmcp_e")).json()["session_id"]
    r = client.get(f"/v1/assist/debug/{sid}", headers=bearer("sbmcp_c"))
    assert r.status_code == 404


def test_remember_tool_cannot_write_outside_scope(fake):
    import asyncio
    from assist.auth import Principal
    from assist.errors import ApiError
    from assist.tools import REGISTRY, ToolContext
    p = Principal("erin", ("erin", "family"), "t", "erin+family")
    ctx = ToolContext(principal=p)
    try:
        asyncio.run(REGISTRY["remember"].handler(ctx, {"fact": "x", "user_id": "cleo"}))
        assert False, "doveva essere negato"
    except ApiError as e:
        assert e.code == "scope.denied"
