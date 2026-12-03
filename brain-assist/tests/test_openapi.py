# SPDX-License-Identifier: AGPL-3.0-only
"""OpenAPI tool servers (SPEC §19.7): document -> tools, registration API,
tools in a turn, risk by HTTP method, phone approval of write operations,
secrets, SSRF guard. The server is a real FastAPI app on 127.0.0.1
(tests/fake_openapi.py). Fictional people: alice (owner), bob (member)."""
import asyncio
import json
import sqlite3
import time

import pytest

import fake_openapi
from conftest import bearer
from test_mcp import FakeNotify

from assist import approvals, notify
from assist.auth import Principal
from assist.mcp_client import netguard, openapi, protocol, registry, store
from assist.tools import ToolContext

KEY = "k" * 40
ALICE = Principal("alice", ("alice",), "app-alice", "alice")


@pytest.fixture(scope="module")
def api_url():
    return fake_openapi.start()


@pytest.fixture
def env(fake, monkeypatch, tmp_path, api_url):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": ["household"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["household"]},
        {"user_id": "household", "display_name": "Household", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice+household", ["alice", "household"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob+household", ["bob", "household"], name="app-bob")
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_OWNERS", "alice")
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "127.0.0.0/8")
    monkeypatch.setenv("MCP_SECRET_KEY", KEY)
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "")
    monkeypatch.setenv("MAIL_OWNERS", "alice")
    # the fake server is an operator-trusted one: only then its «Step 1»/propose_ wording makes a no-approval
    # preview step (V2-C1); the untrusted case has its own tests (test_mcp_pins.py)
    monkeypatch.setenv("MCP_BROKER_TRUSTED", api_url)
    from assist import brain
    brain.reset_cache()
    protocol.reset()
    fake_openapi.STATE.reset()
    yield {"url": api_url}
    protocol.reset()


def H(who="alice"):
    return bearer(f"sbmcp_{who}")


def add_api(client, url, **kw):
    body = {"name": "Pantry", "type": "openapi", "url": url, **kw}
    r = client.post("/v1/mcp/servers", json=body, headers=H())
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    asyncio.run(registry.refresh(sid))
    return sid


def tools_of(p=ALICE, allowed=None, agent=None):
    return {t.name: t for t in registry.tools_for(p, allowed, agent)}


# ── document -> tools ───────────────────────────────────────────────────────

DOC = {
    "openapi": "3.0.3", "info": {"title": "Doc", "version": "1"},
    "components": {"schemas": {
        "Node": {"type": "object", "properties": {"name": {"type": "string"},
                                                  "child": {"$ref": "#/components/schemas/Node"}}},
        "Clash": {"type": "object", "properties": {"id": {"type": "string"}}},
    }},
    "paths": {
        "/nodes/{id}": {
            "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}],
            "get": {"summary": "Read a node", "description": "By id."},
            "put": {"operationId": "save node!", "requestBody": {"required": True, "content": {
                "application/json": {"schema": {"$ref": "#/components/schemas/Clash"}}}}},
        },
        "/nodes": {"post": {"operationId": "make", "requestBody": {"content": {
            "application/json": {"schema": {"$ref": "#/components/schemas/Node"}}}}}},
        "/upload": {"post": {"operationId": "upload", "requestBody": {"required": True, "content": {
            "multipart/form-data": {"schema": {"type": "object"}}}}}},
        "/dup": {"get": {"operationId": "make"}, "options": {"operationId": "ignored"}},
        "/c": {"get": {"operationId": "with_cookie", "parameters": [
            {"name": "sid", "in": "cookie", "required": True, "schema": {"type": "string"}}]}},
    },
}


def test_operations_from_document():
    ops = {o["name"]: o for o in openapi.operations(DOC)}
    assert list(ops) == ["get__nodes_id", "save_node", "make", "make_2"]   # upload/cookie skipped
    g = ops["get__nodes_id"]
    assert g["annotations"]["readOnlyHint"] and g["description"] == "Read a node. By id."
    assert g["inputSchema"]["required"] == ["id"]
    # a body field that collides with a parameter -> one `body` argument
    s = ops["save_node"]
    assert s["openapi"]["body"] == "wrap" and set(s["inputSchema"]["properties"]) == {"id", "body"}
    assert not s["annotations"]["readOnlyHint"]
    # object body merged; the recursive $ref is cut, then sanitised
    m = ops["make"]
    assert m["openapi"] == {"method": "POST", "path": "/nodes", "params": [], "body": "merge",
                            "body_keys": ["name", "child"], "body_required": False}
    clean = registry.sanitize_schema(m["inputSchema"])
    assert "$ref" not in json.dumps(clean) and clean["properties"]["name"] == {"type": "string"}


def test_swagger2_and_bad_documents():
    doc = {"swagger": "2.0", "paths": {"/x": {"post": {"operationId": "x", "parameters": [
        {"name": "payload", "in": "body", "required": True,
         "schema": {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]}},
        {"name": "n", "in": "query", "type": "integer", "description": "count"}]}}}}
    (op,) = openapi.operations(doc)
    assert op["inputSchema"]["properties"] == {"n": {"type": "integer", "description": "count"},
                                               "a": {"type": "integer"}}
    assert op["inputSchema"]["required"] == ["a"] and op["openapi"]["body"] == "merge"
    for bad in ({"paths": {}}, {"openapi": "3.1.0"}, []):
        with pytest.raises(protocol.McpError):
            openapi.operations(bad)


def test_build_request_encodes_and_refuses_traversal():
    plan = openapi.clean_plan({"method": "GET", "path": "/a/{x}", "params": [
        {"name": "x", "in": "path"}, {"name": "q", "in": "query"}, {"name": "X-Mode", "in": "header"}]})
    url, hdrs, body = openapi.build_request("http://h/api/", plan, {"x": "a/b c", "q": [1, True],
                                                                   "X-Mode": "fast\r\nEvil: 1"})
    assert url == "http://h/api/a/a%2Fb%20c?q=1&q=true" and body is None
    assert "\n" not in hdrs["X-Mode"]
    for bad in ({"x": ".."}, {}):
        with pytest.raises(protocol.McpError):
            openapi.build_request("http://h", plan, bad)


def test_old_store_gets_the_new_columns(tmp_path, monkeypatch):
    db = tmp_path / "old.sqlite"
    c = sqlite3.connect(db)
    c.execute("""CREATE TABLE mcp_servers (id TEXT PRIMARY KEY, owner TEXT NOT NULL, slug TEXT NOT NULL
      UNIQUE, name TEXT NOT NULL, url TEXT NOT NULL, transport TEXT NOT NULL DEFAULT 'auto',
      detected_transport TEXT, auth_header TEXT, auth_enc TEXT, enabled INTEGER NOT NULL DEFAULT 1,
      offer_to_eri INTEGER NOT NULL DEFAULT 1, tool_allow TEXT NOT NULL DEFAULT '[]',
      tool_deny TEXT NOT NULL DEFAULT '[]', tool_settings TEXT NOT NULL DEFAULT '{}',
      timeout_s REAL NOT NULL DEFAULT 15, tools_cache TEXT NOT NULL DEFAULT '[]', tools_fetched_at REAL,
      server_info TEXT NOT NULL DEFAULT '{}', last_error TEXT, last_ok_at REAL, created_by TEXT,
      created_at REAL NOT NULL, updated_at REAL NOT NULL)""")
    c.execute("INSERT INTO mcp_servers (id, owner, slug, name, url, created_at, updated_at) "
              "VALUES ('a', 'alice', 'notes', 'Notes', 'http://x/mcp', 1, 1)")
    c.commit()
    c.close()
    monkeypatch.setenv("MCP_STORE", str(db))
    assert store.get("a")["kind"] == "mcp" and store.get("a")["spec_url"] is None


# ── API and tools ───────────────────────────────────────────────────────────

def test_register_list_and_classify(client, env):
    sid = add_api(client, env["url"])
    s = client.get(f"/v1/mcp/servers/{sid}", headers=H()).json()
    assert s["type"] == "openapi" and s["spec_url"] == env["url"] + "/openapi.json"
    assert s["server_info"]["name"] == "Fake Pantry" and s["detected_transport"] == "openapi"
    tools = {t["name"]: t for t in client.get(f"/v1/mcp/servers/{sid}/tools", headers=H()).json()["tools"]}
    assert set(tools) == {"list_items", "get_item", "add_item", "remove_item", "set_tags", "big", "fail", "show", "showbig"}
    li = tools["list_items"]
    assert li["exposed_name"] == "oapi__pantry__list_items" and li["selector"] == "oapi:pantry:list_items"
    assert li["risk"] == "read" and li["risk_source"] == "method" and li["available"]
    assert li["method"] == "GET" and li["path"] == "/items" and li["kind"] == "openapi"
    assert tools["add_item"]["risk"] == "write" and tools["add_item"]["reason"] == "approvals_unavailable"
    assert tools["add_item"]["input_schema"]["required"] == ["title"]
    assert tools["remove_item"]["annotations"]["destructiveHint"]
    cat = client.get("/v1/mcp/catalog", headers=H()).json()["tools"]
    assert {c["type"] for c in cat} == {"openapi"}
    # the type of a saved server is fixed
    r = client.patch(f"/v1/mcp/servers/{sid}", headers=H(), json={"type": "mcp"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "mcp.type_fixed"
    assert "openapi" in client.get("/v1/mcp", headers=H()).json()["types"]


def test_read_tools_run_and_results_are_capped(client, env, monkeypatch):
    add_api(client, env["url"])
    t = tools_of()
    assert list(t) == sorted(t) and "oapi__pantry__add_item" not in t      # write: no approver
    out = asyncio.run(t["oapi__pantry__list_items"].handler(ToolContext(principal=ALICE), {"q": "flo"}))
    assert out.startswith('<dati_esterni fonte="Pantry · list_items"') and out.endswith("</dati_esterni>")
    assert "Flour" in out and "Rice" not in out
    assert fake_openapi.STATE.calls[-1] == {"op": "list_items", "args": {"q": "flo", "limit": 10}}
    out = asyncio.run(t["oapi__pantry__get_item"].handler(ToolContext(principal=ALICE), {"item_id": "9"}))
    assert "reported an error" in out and "404" in out
    out = asyncio.run(t["oapi__pantry__fail"].handler(ToolContext(principal=ALICE), {}))
    assert "backend down" in out
    monkeypatch.setenv("MCP_RESULT_MAX_CHARS", "500")
    out = asyncio.run(t["oapi__pantry__big"].handler(ToolContext(principal=ALICE), {}))
    assert "truncated" in out and len(out) < 700


def test_trusted_write_tools_send_json_bodies(client, env):
    sid = add_api(client, env["url"])
    for op in ("add_item", "set_tags"):
        client.patch(f"/v1/mcp/servers/{sid}/tools/{op}", headers=H(), json={"trusted": True})
    t = tools_of()
    out = asyncio.run(t["oapi__pantry__add_item"].handler(ToolContext(principal=ALICE),
                                                         {"title": "Sugar", "qty": 3}))
    assert "Sugar" in out and fake_openapi.STATE.calls[-1] == {"op": "add_item",
                                                               "args": {"title": "Sugar", "qty": 3}}
    out = asyncio.run(t["oapi__pantry__set_tags"].handler(ToolContext(principal=ALICE), {"body": ["a", "b"]}))
    assert fake_openapi.STATE.calls[-1] == {"op": "set_tags", "args": {"body": ["a", "b"]}}
    # validation errors of the API reach the model, so it can fix the call
    out = asyncio.run(t["oapi__pantry__add_item"].handler(ToolContext(principal=ALICE), {"qty": 0}))
    assert "422" in out


def test_write_operation_needs_phone_approval(client, fake, env, monkeypatch):
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    add_api(client, env["url"])
    fake.llm_reply("", [("oapi__pantry__remove_item", {"item_id": "2"})])
    fake.llm_reply("I asked you on the phone.")
    client.post("/v1/assist", json={"text": "remove the rice"}, headers=H())
    tool_msg = [m for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert "NOTHING has been executed" in tool_msg
    assert not [c for c in fake_openapi.STATE.calls if c["op"] == "remove_item"]
    req = fn.sent[-1]["payload"]["approval"]
    r = client.post(f"/v1/app/approvals/{req['id']}", headers=H(),
                    json={"decision": "approve", "nonce": req["nonce"]})
    assert r.status_code == 200, r.text
    for _ in range(100):
        if approvals.get(req["id"])["status"] in ("executed", "failed"):
            break
        time.sleep(0.02)
    assert approvals.get(req["id"])["status"] == "executed"
    assert fake_openapi.STATE.calls[-1] == {"op": "remove_item", "args": {"item_id": "2"}}


def test_turn_offers_openapi_tools_last_and_agents_select_them(client, fake, env):
    add_api(client, env["url"], offer_to_eri=False)
    assert tools_of() == {}
    # selectors never cross kinds
    assert tools_of(allowed=["mcp:*"]) == {}
    assert list(tools_of(allowed=["oapi:pantry:list_*"])) == ["oapi__pantry__list_items"]
    cat = client.get("/v1/agents/tools", headers=H()).json()["tools"]
    assert "oapi__pantry__get_item" in [c["name"] for c in cat]
    a = client.post("/v1/agents", headers=H(), json={"name": "Pantry", "tools": ["oapi__pantry__*"]})
    assert a.status_code == 201, a.text
    fake.llm_reply("", [("oapi__pantry__list_items", {})])
    fake.llm_reply("Two items.")
    d = client.post("/v1/assist", json={"text": "what is in the pantry?", "agent_id": a.json()["id"]},
                    headers=H()).json()
    names = [t["function"]["name"] for t in fake.llm_requests[-2]["tools"]]
    oapi = [n for n in names if n.startswith("oapi__")]
    assert oapi == sorted(oapi) and names[-len(oapi):] == oapi and d["text"] == "Two items."
    assert fake_openapi.STATE.calls[-1]["op"] == "list_items"


def test_agent_block_names_the_external_tools(client, fake, env):
    """Regression: the agent's «Tools enabled for this agent» line listed only
    the built-in tools, so the model was told NOT to call the OpenAPI/MCP tools
    it had been given and answered that they were unavailable."""
    add_api(client, env["url"], offer_to_eri=False)
    a = client.post("/v1/agents", headers=H(), json={
        "name": "Media", "tools": ["ask_brain", "web_search", "oapi__pantry__*"]}).json()
    fake.llm_reply("ok")
    client.post("/v1/assist", json={"text": "what is in the pantry?", "agent_id": a["id"], "client": "chat"},
                headers=H())
    user = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "user"][-1]["content"]
    line = next(x for x in user.splitlines() if x.startswith("[Tools enabled for this agent"))
    assert "oapi__pantry__list_items" in line and "oapi__pantry__add_item" not in line  # not offered
    offered = {t["function"]["name"] for t in fake.llm_requests[-1]["tools"]}
    assert "oapi__pantry__list_items" in offered


def test_secret_spec_origin_and_probe(client, env, monkeypatch):
    monkeypatch.setattr(netguard, "RESOLVER", lambda h, p: ["127.0.0.1"])
    url = env["url"] + "/secure"
    r = client.post("/v1/mcp/test", headers=H(), json={"type": "openapi", "url": url}).json()
    assert not r["ok"] and r["error"]["code"] == "openapi.http_401"
    auth = {"header": "Authorization", "value": "Bearer test-secret"}
    r = client.post("/v1/mcp/test", headers=H(), json={"type": "openapi", "url": url, "auth": auth}).json()
    assert r["ok"] and r["tools_count"] == 1 and r["transport"] == "openapi"
    sid = add_api(client, url, name="Locked", auth=auth)
    out = asyncio.run(tools_of()["oapi__locked__count_items"].handler(ToolContext(principal=ALICE), {}))
    assert '"count":2' in out
    # the secret is not sent to a document on another origin
    other = url.replace("127.0.0.1", "localhost") + "/openapi.json"
    r = client.patch(f"/v1/mcp/servers/{sid}", headers=H(), json={"spec_url": other})
    assert r.status_code == 200 and r.json()["spec_url"] == other
    with pytest.raises(protocol.McpError) as e:
        asyncio.run(registry.refresh(sid))
    assert e.value.code == "openapi.http_401"


def test_ssrf_guard_applies_to_base_and_document(client, env, monkeypatch):
    r = client.post("/v1/mcp/servers", headers=H(), json={
        "name": "x", "type": "openapi", "url": env["url"], "spec_url": "http://169.254.169.254/openapi.json"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "mcp.url_blocked"
    monkeypatch.delenv("MCP_ALLOWED_NETWORKS")
    r = client.post("/v1/mcp/servers", headers=H(), json={"name": "x", "type": "openapi", "url": env["url"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "mcp.url_blocked"


# ── SPEC §312: a tool result's `display` is lifted onto the step ───────────────

def _run_lift(t, name, args=None):
    from assist.tools import open_report, close_report
    rep, tok = open_report("c1")
    try:
        out = asyncio.run(t[name].handler(ToolContext(principal=ALICE), args or {}))
    finally:
        close_report(tok)
    return out, rep


def test_valid_display_is_lifted_and_the_model_sees_a_stub(client, env):
    add_api(client, env["url"])
    t = tools_of()
    out, rep = _run_lift(t, "oapi__pantry__show", {"kind": "ok"})
    d = rep["display"]
    assert d["type"] == "progress_list" and [i["status"] for i in d["items"]] == ["done", "downloading", "queued"]
    assert d["items"][1]["progress"] == 0.4 and d["summary"] == "1 of 3 done"
    assert "shown_to_person" in out and "Dune" not in out and "esito" in out      # per-item fields kept
    # persisted in the history through the step log
    import asyncio as aio
    from assist.steps import StepLog
    log = StepLog(None, "t1")
    aio.run(log.tool_start("c1", "show", {}))
    aio.run(log.tool_end("c1", "show", {}, True, 5, display=rep["display"]))
    assert log.stored()[-1]["display"]["items"][0]["label"] == "Dune"


def test_invalid_display_is_ignored_and_never_fails(client, env):
    add_api(client, env["url"])
    t = tools_of()
    for kind in ("bad", "empty"):
        out, rep = _run_lift(t, "oapi__pantry__show", {"kind": kind})
        assert "display" not in rep and "reported an error" not in out and "imported" in out
    out, rep = _run_lift(t, "oapi__pantry__show", {"kind": "html"})
    lab = rep["display"]["items"][0]["label"]
    assert "<" not in lab and ">" not in lab
    out, rep = _run_lift(t, "oapi__pantry__show", {"kind": "many"})
    assert len(rep["display"]["items"]) == 100 and all(len(i["label"]) == 120 for i in rep["display"]["items"])


def test_display_lifts_even_when_the_result_exceeds_the_model_cap(client, env, monkeypatch):
    add_api(client, env["url"])
    t = tools_of()
    monkeypatch.setenv("MCP_RESULT_MAX_CHARS", "500")
    out, rep = _run_lift(t, "oapi__pantry__showbig")
    assert rep["display"]["items"][0]["label"] == "Dune" and "Dune" not in out


def test_lift_unit_model_text_is_not_larger_than_before():
    from assist.mcp_client import display as dm
    import json as js
    disp = {"type": "progress_list", "items": [{"id": str(i), "label": "L" * 100, "status": "done"} for i in range(50)]}
    res = {"content": [{"type": "text", "text": js.dumps({"x": 1, "display": disp})}]}
    new, pl = dm.lift(res)
    assert pl and len(new["content"][0]["text"]) < len(res["content"][0]["text"]) / 10 + 200
    sc, pl2 = dm.lift({"structuredContent": {"display": disp}})
    assert pl2 and sc["structuredContent"]["display"]["shown_to_person"] is True
    assert dm.lift({"content": [{"type": "text", "text": "not json"}]})[1] is None


def test_structured_and_text_both_get_the_stub_and_note_text_is_stubbed():
    from assist.mcp_client import display as dm
    import json as js
    disp = {"type": "progress_list", "items": [{"id": "a", "label": "SecretTitle", "status": "done"}]}
    body = {"rows": [1], "display": disp}
    res = {"structuredContent": body, "content": [{"type": "text", "text": js.dumps(body)}]}
    new, pl = dm.lift(res)
    assert pl and "shown_to_person" in new["content"][0]["text"] and "SecretTitle" not in new["content"][0]["text"]
    assert "SecretTitle" not in js.dumps(new["structuredContent"]) and new["content"][0]["text"].index("display") < 5
    assert "SecretTitle" not in dm.stub_text(js.dumps(body)) and dm.stub_text("plain") == "plain"
    assert dm.clean({"type": "progress_list", "items": [{"id": "a", "label": "Rock <3", "status": "done"}]})["items"][0]["label"] == "Rock <3"
