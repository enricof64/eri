# SPDX-License-Identifier: MPL-2.0
"""SPEC §891: per-agent tool authorisation (allow | ask | deny), per person. Fictional people: alice (an MCP
owner), bob (a member, not an owner), carol. The tool server is the real one on 127.0.0.1 (tests/fake_mcp.py);
the tool lists of extra tools are set straight in the store, so no other test's tool count changes."""
import asyncio
import os

import pytest

import fake_mcp
from conftest import bearer

from assist import approval_policy, notify
from assist.agents import service as agents
from assist.mcp_client import agent_modes as AM
from assist.mcp_client import protocol, registry, store
from assist.auth import Principal
from assist.tools import ToolContext

KEY = "k" * 40


@pytest.fixture(scope="module")
def mcp_url():
    return fake_mcp.start()


@pytest.fixture
def env(fake, monkeypatch, tmp_path, mcp_url):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": ["household"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["household"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
        {"user_id": "household", "display_name": "Household", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice+household", ["alice", "household"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob+household", ["bob", "household"], name="app-bob")
    fake.add_token("sbmcp_carol", "carol", ["carol"], name="app-carol")
    fake.add_token("sbmcp_all", "all", ["all"], name="app-alice")
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("AGENTS_STORE", str(tmp_path / "agents.sqlite"))
    monkeypatch.setenv("MCP_OWNERS", "alice")
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "127.0.0.0/8")
    monkeypatch.setenv("MCP_SECRET_KEY", KEY)
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice,app-bob")
    monkeypatch.setenv("MAIL_OWNERS", "alice")
    monkeypatch.setattr(registry, "_refresh_later", lambda sid: None)       # no background refresh racing the test's tools
    monkeypatch.delenv("AGENT_TOOL_MODES", raising=False)
    monkeypatch.delenv("AGENT_TOOL_FLOOR", raising=False)
    from assist import brain
    brain.reset_cache()
    protocol.reset()
    fake_mcp.STATE.reset()
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    yield {"url": mcp_url, "notify": fn}
    protocol.reset()


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None):
        self.sent.append({"user_id": user_id, "payload": payload, "category": category})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1")


def H(who="alice"):
    return bearer(f"sbmcp_{who}")


EXTRA = [  # tools added on top of the fake server's own: a floor-named write, a preview and its confirm step
    {"name": "delete_note", "description": "Delete a note.", "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"readOnlyHint": False, "destructiveHint": True}},
    {"name": "preview_cleanup", "description": "Step 1: preview a cleanup.", "inputSchema": {"type": "object"},
     "annotations": {"readOnlyHint": True}},
    {"name": "commit_cleanup", "description": "Run the cleanup.", "inputSchema": {"type": "object"},
     "annotations": {"readOnlyHint": False, "destructiveHint": True}},
]


def add_server(client, url, owner=None, extra=False, monkeypatch=None, **kw):
    body = {"name": "Notes", "url": url, **kw, **({"owner": owner} if owner else {})}
    if extra:
        fake_mcp.TOOLS.extend(EXTRA)
    try:
        r = client.post("/v1/mcp/servers", json=body, headers=H())
        assert r.status_code == 201, r.text
        sid = r.json()["id"]
        asyncio.run(registry.refresh(sid))
    finally:
        if extra:
            del fake_mcp.TOOLS[-len(EXTRA):]
    if extra:      # the owner opts the preview step in (a server's own «Step 1» wording is only its claim)
        client.patch(f"/v1/mcp/servers/{sid}/tools/preview_cleanup", headers=H(), json={"preview": True})
    return sid


def make_agent(client, who="alice", **kw):
    r = client.post("/v1/agents", headers=H(who), json={"name": "Notes agent", "tools": ["mcp__notes__*"], **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def modes(client, aid, body, who="alice"):
    return client.put(f"/v1/agents/{aid}/tool-modes", headers=H(who), json={"modes": body})


def tool_of(view, name):
    for s in view["servers"]:
        for t in s["tools"]:
            if t["name"] == name:
                return t
    raise AssertionError(name)


def principal(who="alice"):
    return Principal(who, (who, "household"), f"app-{who}", who)


def run(handler, p, aid, args=None):
    ctx = ToolContext(principal=p, agent_id=aid, channel={"channel": "app"})
    return asyncio.run(handler(ctx, args or {}))


def handlers(p):
    return {t.name: t.handler for t in registry.tools_for(p)}


# ── the listing ─────────────────────────────────────────────────────────────

def test_listing_shows_every_tool_with_default_kind_and_no_call(client, fake, env):
    add_server(client, env["url"] + "/mcp", extra=True)
    aid = make_agent(client)
    calls = len(fake_mcp.STATE.calls)
    v = client.get(f"/v1/agents/{aid}/tool-modes", headers=H()).json()
    assert len(fake_mcp.STATE.calls) == calls            # it never calls a tool
    assert v["modes"] == ["allow", "ask", "deny"] and v["can_widen"] is True
    names = {t["name"] for s in v["servers"] for t in s["tools"]}
    assert {"search_notes", "create_note", "delete_note", "preview_cleanup", "commit_cleanup"} <= names
    read, write = tool_of(v, "search_notes"), tool_of(v, "create_note")
    assert (read["kind"], read["default"], read["mode"], read["set"]) == ("read", "allow", "allow", None)
    assert (write["kind"], write["default"], write["mode"]) == ("write", "ask", "ask")
    assert tool_of(v, "delete_note")["kind"] == "destructive"
    assert tool_of(v, "delete_note")["locked"] == "name_destructive"
    assert tool_of(v, "create_note")["locked"] is None
    assert tool_of(v, "commit_cleanup")["locked"] in ("name_destructive", "confirm_step")
    assert tool_of(v, "preview_cleanup")["kind"] in ("read", "preview")
    assert read["annotations"]["readOnlyHint"] is True and read["offered"] is True


def test_capability_flag_and_kill_switch(client, fake, env, monkeypatch):
    assert client.get("/v1/agents/tools", headers=H()).json()["autonomy"]["tool_modes"] is True
    aid = make_agent(client)
    monkeypatch.setenv("AGENT_TOOL_MODES", "off")
    assert "tool_modes" not in client.get("/v1/agents/tools", headers=H()).json()["autonomy"]
    assert client.get(f"/v1/agents/{aid}/tool-modes", headers=H()).status_code == 404


def test_service_token_and_unknown_things_are_refused(client, fake, env):
    add_server(client, env["url"] + "/mcp")
    aid = make_agent(client)
    assert client.get(f"/v1/agents/{aid}/tool-modes", headers=H("all")).status_code == 403
    assert client.get("/v1/agents/nope/tool-modes", headers=H()).status_code == 404
    assert client.get(f"/v1/agents/{aid}/tool-modes", headers=H("carol")).status_code == 404   # not hers
    r = modes(client, aid, {"mcp:notes:ghost": "ask"})
    assert r.status_code == 422
    assert modes(client, aid, {"mcp:notes:search_notes": "maybe"}).status_code == 422
    assert tool_of(client.get(f"/v1/agents/{aid}/tool-modes", headers=H()).json(), "search_notes")["set"] is None


# ── enforcement ─────────────────────────────────────────────────────────────

def test_no_settings_behaves_as_before(client, fake, env):
    add_server(client, env["url"] + "/mcp")
    aid = make_agent(client)
    p = principal()
    h = handlers(p)
    assert "Found 2 notes" in run(h["mcp__notes__search_notes"], p, aid, {"query": "x"})
    out = run(h["mcp__notes__create_note"], p, aid, {"text": "hi"})
    assert "NOTHING has been executed" in out
    assert not [c for c in fake_mcp.STATE.calls if c["name"] == "create_note"]


def test_ask_puts_a_read_tool_and_a_trusted_tool_behind_the_card(client, fake, env, monkeypatch):
    sid = add_server(client, env["url"] + "/mcp")
    client.patch(f"/v1/mcp/servers/{sid}/tools/create_note", headers=H(), json={"trusted": True})
    aid = make_agent(client)
    p = principal()
    # the approval policy would make this automatic: the explicit `ask` must win
    monkeypatch.setattr(approval_policy, "evaluate", lambda *a, **k: approval_policy.Decision(approval_policy.AUTO,
                                                                                               rule="auto:x"))
    r = modes(client, aid, {"mcp:notes:search_notes": "ask", "mcp:notes:create_note": "ask"})
    assert r.status_code == 200 and r.json()["changed"] == 2
    h = handlers(p)
    for tool, args in (("mcp__notes__search_notes", {"query": "x"}), ("mcp__notes__create_note", {"text": "t"})):
        out = run(h[tool], p, aid, args)
        assert "NOTHING has been executed" in out, out
    assert not [c for c in fake_mcp.STATE.calls if c["name"] in ("search_notes", "create_note")]
    assert [s for s in env["notify"].sent if s["category"] == "approval"]
    # the same tool on ANOTHER agent (no row) is unchanged
    other = make_agent(client)
    assert "Found 2 notes" in run(h["mcp__notes__search_notes"], p, other, {"query": "x"})


def test_deny_removes_the_tool_from_the_turn_and_refuses_a_call(client, fake, env):
    add_server(client, env["url"] + "/mcp")
    aid = make_agent(client)
    assert modes(client, aid, {"mcp:notes:search_notes": "deny"}).status_code == 200
    fake.llm_reply("ok")
    client.post("/v1/assist", json={"text": "hi", "agent_id": aid}, headers=H())
    names = [t["function"]["name"] for t in fake.llm_requests[-1]["tools"]]
    assert "mcp__notes__search_notes" not in names and "mcp__notes__create_note" in names
    p = principal()
    out = run(handlers(p)["mcp__notes__search_notes"], p, aid, {"query": "x"})
    assert "switched off" in out and not [c for c in fake_mcp.STATE.calls if c["name"] == "search_notes"]
    # without the row (back to the default) it is offered again
    assert modes(client, aid, {"mcp:notes:search_notes": None}).status_code == 200
    fake.llm_reply("ok")
    client.post("/v1/assist", json={"text": "hi", "agent_id": aid}, headers=H())
    assert "mcp__notes__search_notes" in [t["function"]["name"] for t in fake.llm_requests[-1]["tools"]]


def test_allow_runs_a_write_without_a_card_but_not_inside_the_floor(client, fake, env):
    add_server(client, env["url"] + "/mcp", extra=True)
    aid = make_agent(client)
    p = principal()
    assert modes(client, aid, {"mcp:notes:create_note": "allow"}).status_code == 200
    out = run(handlers(p)["mcp__notes__create_note"], p, aid, {"text": "plain"})
    assert "Note created: plain" in out
    # the floor: refused by the API, and a row that got in anyway still asks at run time
    r = modes(client, aid, {"mcp:notes:delete_note": "allow"})
    assert r.status_code == 422
    sid = store.by_slug("notes")["id"]
    agents.store().set_tool_modes(aid, "alice", [(sid, "delete_note", "allow")], by="test")
    v = client.get(f"/v1/agents/{aid}/tool-modes", headers=H()).json()
    t = tool_of(v, "delete_note")
    assert t["set"] == "allow" and t["mode"] == "ask" and t["locked"] == "name_destructive"
    out = run(handlers(p)["mcp__notes__delete_note"], p, aid, {})
    assert "NOTHING has been executed" in out and not [c for c in fake_mcp.STATE.calls if c["name"] == "delete_note"]
    # the confirm step of a two-step tool is in the floor as well
    assert modes(client, aid, {"mcp:notes:commit_cleanup": "allow"}).status_code == 422


def test_allow_never_survives_the_automatic_continuation(client, fake, env):
    add_server(client, env["url"] + "/mcp")
    aid = make_agent(client)
    modes(client, aid, {"mcp:notes:create_note": "allow"})
    p = principal()
    ctx = ToolContext(principal=p, agent_id=aid, channel={"channel": "app", "auto_resume": True})
    out = asyncio.run(handlers(p)["mcp__notes__create_note"](ctx, {"text": "x"}))
    assert "NOTHING has been executed" in out


def test_operator_list_and_policy_never_are_in_the_floor(client, fake, env, monkeypatch):
    add_server(client, env["url"] + "/mcp")
    aid = make_agent(client)
    monkeypatch.setenv("AGENT_TOOL_FLOOR", "mcp__notes__create_*")
    assert modes(client, aid, {"mcp:notes:create_note": "allow"}).status_code == 422
    monkeypatch.delenv("AGENT_TOOL_FLOOR")
    monkeypatch.setattr(approval_policy, "rules", lambda: {"mcp:notes.create_note": approval_policy.NEVER})
    assert modes(client, aid, {"mcp:notes:create_note": "allow"}).status_code == 422


@pytest.mark.parametrize("name,cat", [
    ("delete_note", "destructive"), ("RemoveItem", "destructive"), ("commit_activity_deletions", "destructive"),
    ("send_message", "outbound"), ("share_file", "outbound"), ("pay_invoice", "payment"), ("transfer_funds", "payment"),
    ("create_api_key", "credential"), ("HassTurnOn", "hardware"), ("unlock_door", "hardware"),
    ("create_note", None), ("update_budget", None), ("commit_budget_change", None), ("record_activity", None)])
def test_floor_name_categories(name, cat):
    assert AM.name_category(name) == cat


def test_token_argument_and_changed_schema_are_in_the_floor():
    f = AM.floor_reason("notes", "create_note", "mcp__notes__create_note", "mcp:notes:create_note")
    assert f is None
    assert AM.floor_reason("notes", "create_note", "x", "y", has_token_arg=True) == "token_arg"
    assert AM.floor_reason("notes", "create_note", "x", "y", schema_changed=True) == "schema_changed"
    assert AM.floor_reason("notes", "create_note", "x", "y", confirm_step=True) == "confirm_step"


# ── who may do what ─────────────────────────────────────────────────────────

def test_a_member_who_cannot_trust_tools_cannot_widen_but_can_tighten(client, fake, env):
    add_server(client, env["url"] + "/mcp", owner="household")
    aid = make_agent(client, visibility="everyone")
    r = modes(client, aid, {"mcp:notes:create_note": "allow"}, who="bob")
    assert r.status_code == 403
    v = client.get(f"/v1/agents/{aid}/tool-modes", headers=H("bob")).json()
    assert v["can_widen"] is False and tool_of(v, "create_note")["locked"] == "not_manager"
    assert modes(client, aid, {"mcp:notes:search_notes": "deny", "mcp:notes:create_note": "ask"}, who="bob").status_code == 200


def test_rows_are_per_person_on_a_shared_agent(client, fake, env):
    add_server(client, env["url"] + "/mcp", owner="household")
    aid = make_agent(client, visibility="everyone")
    assert modes(client, aid, {"mcp:notes:search_notes": "deny"}, who="alice").status_code == 200
    a = tool_of(client.get(f"/v1/agents/{aid}/tool-modes", headers=H("alice")).json(), "search_notes")
    b = tool_of(client.get(f"/v1/agents/{aid}/tool-modes", headers=H("bob")).json(), "search_notes")
    assert a["mode"] == "deny" and b["mode"] == "allow" and b["set"] is None
    pb = principal("bob")
    assert "Found 2 notes" in run(handlers(pb)["mcp__notes__search_notes"], pb, aid, {"query": "x"})
    pa = principal("alice")
    assert "switched off" in run(handlers(pa)["mcp__notes__search_notes"], pa, aid, {"query": "x"})
    # a PRIVATE agent of alice is invisible to carol, modes included
    private = make_agent(client)
    assert client.put(f"/v1/agents/{private}/tool-modes", headers=H("carol"), json={"modes": {}}).status_code == 404
    # bob's history shows nothing of alice's changes
    assert client.get(f"/v1/agents/{aid}/tool-modes/history", headers=H("bob")).json()["results"] == []


def test_all_or_nothing_and_history(client, fake, env):
    add_server(client, env["url"] + "/mcp")
    aid = make_agent(client)
    r = modes(client, aid, {"mcp:notes:search_notes": "ask", "mcp:notes:ghost": "deny"})
    assert r.status_code == 422
    assert tool_of(client.get(f"/v1/agents/{aid}/tool-modes", headers=H()).json(), "search_notes")["set"] is None
    assert modes(client, aid, {"mcp:notes:search_notes": "ask"}).json()["changed"] == 1
    assert modes(client, aid, {"mcp:notes:search_notes": "ask"}).json()["changed"] == 0     # no change, no log row
    modes(client, aid, {"mcp:notes:search_notes": None})
    h = client.get(f"/v1/agents/{aid}/tool-modes/history", headers=H()).json()["results"]
    assert [(x["tool"], x["before"], x["after"], x["server"]) for x in h] == [
        ("search_notes", "ask", None, "notes"), ("search_notes", None, "ask", "notes")]
    assert h[0]["by"] == "app-alice" and h[0]["via"] == "api"


# ── template defaults ───────────────────────────────────────────────────────

def test_preset_defaults_can_only_tighten(client, fake, env):
    add_server(client, env["url"] + "/mcp")
    preset = {"name": "Notes preset", "tools": ["mcp__notes__*"], "instructions": "x",
              "tool_modes": {"mcp:notes:search_notes": "deny", "mcp:notes:create_note": "allow", "bad": "ask"}}
    r = client.post("/v1/agents/import", headers=H(), json={"preset": preset})
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    v = client.get(f"/v1/agents/{aid}/tool-modes", headers=H()).json()
    assert v["defaults"] == {"mcp:notes:search_notes": "deny"}
    t = tool_of(v, "search_notes")
    assert t["mode"] == "deny" and t["source"] == "template"
    assert tool_of(v, "create_note")["set"] is None                # the widening default was dropped
    fake.llm_reply("ok")
    client.post("/v1/assist", json={"text": "hi", "agent_id": aid}, headers=H())
    assert "mcp__notes__search_notes" not in [t["function"]["name"] for t in fake.llm_requests[-1]["tools"]]
    # the person's own row wins over the template's default (they may relax a `deny` to `ask`)
    assert modes(client, aid, {"mcp:notes:search_notes": "ask"}).status_code == 200
    assert tool_of(client.get(f"/v1/agents/{aid}/tool-modes", headers=H()).json(), "search_notes")["source"] == "person"
    assert client.get(f"/v1/agents/{aid}/export", headers=H()).json()["tool_modes"] == {"mcp:notes:search_notes": "deny"}


def test_a_deny_set_after_the_card_was_shown_still_wins(client, fake, env):
    add_server(client, env["url"] + "/mcp")
    aid = make_agent(client)
    p = principal()
    out = run(handlers(p)["mcp__notes__create_note"], p, aid, {"text": "late"})
    assert "NOTHING has been executed" in out
    modes(client, aid, {"mcp:notes:create_note": "deny"})
    from assist import approvals
    row = approvals._rows("SELECT * FROM approvals WHERE kind='mcp'")[0]
    ok, _title, _body = asyncio.run(registry.execute_approved(row))
    assert ok is False and not [c for c in fake_mcp.STATE.calls if c["name"] == "create_note"]


# ── a secret kept in a file (SPEC §891.4) ───────────────────────────────────

@pytest.fixture
def secrets(tmp_path, monkeypatch):
    root = tmp_path / "secrets"
    for who in ("alice", "bob", "household"):
        (root / who).mkdir(parents=True)
    monkeypatch.setenv("MCP_SECRET_FILES_DIR", str(root))
    return root


def secure_body(file="tok", owner=None, **kw):
    return {"name": "Secure", "url": "URL/secure/mcp", "auth": {"header": "Authorization", "file": file,
                                                                 "prefix": "Bearer ", **kw},
            **({"owner": owner} if owner else {})}


def post_secure(client, env, **kw):
    body = secure_body(**kw)
    body["url"] = env["url"] + "/secure/mcp"
    if "owner" in kw:
        body["owner"] = kw["owner"]
        body["auth"].pop("owner", None)
    return client.post("/v1/mcp/servers", json=body, headers=H())


def test_secret_file_is_read_at_call_time_and_never_returned(client, fake, env, secrets):
    (secrets / "alice" / "tok").write_text("test-secret\n")
    r = post_secure(client, env)
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert r.json()["auth"] == {"header": "Authorization", "configured": True, "file": "tok"}
    assert r.json()["auth_type"] == "header"
    assert "test-secret" not in r.text and "test-secret" not in repr(store.get(sid))
    asyncio.run(registry.refresh(sid))                           # the file's token opens /secure
    assert store.get(sid)["tools_cache"] and not store.get(sid).get("last_error")
    (secrets / "alice" / "tok").write_text("rotated\n")          # a rotated token is used at once, no re-save
    with pytest.raises(protocol.McpError):
        asyncio.run(registry.refresh(sid))
    (secrets / "alice" / "tok").write_text("test-secret")
    asyncio.run(registry.refresh(sid))
    # a PATCH to a typed secret drops the file reference
    assert client.patch(f"/v1/mcp/servers/{sid}", headers=H(),
                        json={"auth": {"header": "Authorization", "value": "Bearer test-secret"}}).json()["auth"].get("file") is None


def test_secret_file_is_confined_to_the_servers_own_folder(client, fake, env, secrets, tmp_path):
    (secrets / "alice" / "tok").write_text("test-secret")
    (secrets / "bob" / "bobtok").write_text("bob-secret")
    outside = tmp_path / "outside"
    outside.write_text("x-secret")
    (secrets / "alice" / "link").symlink_to(secrets / "bob" / "bobtok")
    (secrets / "alice" / "link2").symlink_to(outside)
    for bad in ("../bob/bobtok", "/etc/passwd", "link", "link2", "nope", "a//b", ".."):
        r = post_secure(client, env, file=bad)
        assert r.status_code in (422,), (bad, r.status_code)
        assert "bob-secret" not in r.text and "x-secret" not in r.text
    # a shared account's server reads ITS folder, not alice's
    assert post_secure(client, env, owner="household").status_code == 422
    # not enabled = refused with its own code
    import os
    os.environ.pop("MCP_SECRET_FILES_DIR")
    r = post_secure(client, env)
    assert r.status_code == 422 and "MCP_SECRET_FILES_DIR" in r.text


def test_secret_file_content_is_checked_and_not_echoed(client, fake, env, secrets):
    (secrets / "alice" / "two").write_text("line1-secret\nline2")
    (secrets / "alice" / "big").write_text("s" * 5000)
    (secrets / "alice" / "empty").write_text("\n")
    for f in ("two", "big", "empty"):
        r = post_secure(client, env, file=f)
        assert r.status_code == 422 and "line1-secret" not in r.text and "sssss" not in r.text
    (secrets / "alice" / "tok").write_text("ok-token")
    assert client.post("/v1/mcp/servers", headers=H(), json={
        **secure_body(), "url": env["url"] + "/secure/mcp",
        "auth": {"header": "Authorization", "file": "tok", "value": "x"}}).status_code == 422     # both: refused


def test_template_takes_a_token_file_instead_of_a_token(client, fake, env, secrets):
    from assist.mcp_client import templates
    tp = templates.get("wealthfolio-native")
    body = templates.build(tp, {"base": "http://wealthfolio:8088", "token_file": "wf_mcp_read"})
    assert body["auth"] == {"header": "Authorization", "file": "wf_mcp_read", "prefix": "Bearer "}
    assert [f["required"] for f in templates.public(tp, "en")["fields"] if f["key"] in ("token", "token_file")] == [False, False]
    with pytest.raises(Exception):
        templates.build(tp, {"base": "http://wealthfolio:8088"})


def test_allow_is_never_used_for_somebody_elses_connector_or_outside_the_owners_chat(client, fake, env, monkeypatch):
    add_server(client, env["url"] + "/mcp")
    aid = make_agent(client)
    modes(client, aid, {"mcp:notes:create_note": "allow"})
    p = principal()
    h = handlers(p)["mcp__notes__create_note"]
    # a schedule, a trigger, a mail or WhatsApp: no «allow» without the card
    for ch in ("schedule", "whatsapp", "mail", ""):
        out = asyncio.run(h(ToolContext(principal=p, agent_id=aid, channel={"channel": ch}), {"text": f"x{ch}"}))
        assert "nothing" in out.lower() and "Note created" not in out, (ch, out)    # a card, or the cap of waiting cards
    # the call runs as another person (a shared conversation): the owner's row does not apply
    from assist import caller
    monkeypatch.setattr(caller, "acting_user", lambda *a, **k: "bob")
    out = asyncio.run(h(ToolContext(principal=p, agent_id=aid, channel={"channel": "app"}), {"text": "y"}))
    assert "nothing" in out.lower() and "Note created" not in out
    assert not [c for c in fake_mcp.STATE.calls if c["name"] == "create_note"]


# ── the Wealthfolio catalogue: which writes an owner can free (SPEC §891.3) ─

def test_wealthfolio_catalogue_table_of_free_able_writes():
    import json
    from pathlib import Path
    cat = json.loads((Path(__file__).resolve().parents[2] / "integrations" / "portfolio-tracker" / "mcp" / "catalog.json")
                     .read_text(encoding="utf-8"))
    tools = [{"name": t["tool"], "description": "d", "input_schema": {"type": "object"},
              "annotations": {"readOnlyHint": t["readOnlyHint"], "destructiveHint": t["destructiveHint"]}}
             for t in cat["tools"]]
    assert len(tools) == 83
    srv = {"id": "s", "slug": "wealthfolio", "kind": "mcp", "tools_cache": tools, "tool_settings": {},
           "tool_allow": [], "tool_deny": [], "server_info": {}}
    free, locked, nocard = [], {}, 0
    for e in registry.entries(srv):
        if not e["needs_approval"]:
            nocard += 1
            continue
        why = AM.floor_reason("wealthfolio", e["name"], e["exposed_name"], e["selector"],
                              confirm_step=registry._is_confirm_step(srv, e),
                              destructive=e["annotations"].get("destructiveHint") is True)
        if why is None:
            free.append(e["name"])
        else:
            locked[e["name"]] = why
    assert nocard == 57 and len(free) + len(locked) == 26
    assert sorted(free) == sorted([
        "commit_asset_classification_draft", "commit_budget_change", "commit_categorization_preset",
        "commit_categorization_rule", "commit_categorization_rule_change", "commit_spending_allocation_clear",
        "commit_spending_event", "commit_spending_event_tag", "commit_spending_splits", "refresh_market_data",
        "rerun_categorization_rules", "commit_transaction_categories", "commit_transaction_category",
        "commit_transaction_category_change"])
    # the irreversible families keep their lock, with the code the UI translates
    assert locked["commit_activity_deletions"] == "name_destructive" and locked["unlink_transfer_activities"] == "name_destructive"
    assert locked["link_transfer_activities"] == "name_payment"
    for n in ("commit_account_change", "commit_holdings_snapshot", "commit_activity_updates", "commit_activity_import",
              "commit_asset_update", "commit_quote_import", "commit_activity_draft", "commit_alternative_asset"):
        assert locked[n] == "confirm_step", n
    # a reversible family never frees a token-carrying call or a listed name
    assert AM.floor_reason("wealthfolio", "commit_budget_change", "x", "y", has_token_arg=True) == "token_arg"
    assert AM.floor_reason("wealthfolio", "delete_budget", "x", "y") == "name_destructive"


def test_destructive_hint_locks_a_write_outside_the_reversible_families():
    assert AM.floor_reason("notes", "archive_note", "x", "y", destructive=True) == "destructive_hint"
    assert AM.floor_reason("notes", "archive_note", "x", "y", destructive=False) is None
    assert AM.floor_reason("wealthfolio", "commit_budget_change", "x", "y", destructive=True, confirm_step=True) is None


def test_ask_on_a_preview_step_is_refused(client, fake, env):
    add_server(client, env["url"] + "/mcp", extra=True)
    aid = make_agent(client)
    r = modes(client, aid, {"mcp:notes:preview_cleanup": "ask"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "agents.tool_mode_preview"
    t = tool_of(client.get(f"/v1/agents/{aid}/tool-modes", headers=H()).json(), "preview_cleanup")
    assert t["ask_blocked"] == "preview" and t["kind"] == "preview"
    assert modes(client, aid, {"mcp:notes:preview_cleanup": "deny"}).status_code == 200
    # a row that got in anyway (old data) is ignored at run time, not turned into a card
    sid = store.by_slug("notes")["id"]
    agents.store().set_tool_modes(aid, "alice", [(sid, "preview_cleanup", "ask")], by="test")
    assert tool_of(client.get(f"/v1/agents/{aid}/tool-modes", headers=H()).json(), "preview_cleanup")["mode"] == "allow"


def probe(client, env, file="tok", owner=None, **auth):
    body = {"url": env["url"] + "/secure/mcp",
            "auth": {"header": "Authorization", "file": file, "prefix": "Bearer ", **auth}}
    if owner:
        body["owner"] = owner
    return client.post("/v1/mcp/test", json=body, headers=H())


def test_unsaved_probe_sends_the_secret_file_as_header(client, env, secrets):
    (secrets / "alice" / "tok").write_text("test-secret\n")
    r = probe(client, env)
    assert r.status_code == 200 and r.json()["ok"] and r.json()["tools_count"] == 4, r.text
    assert "test-secret" not in r.text
    (secrets / "alice" / "tok").write_text("wrong-secret\n")
    r = probe(client, env)
    assert r.json()["error"]["code"] == "mcp.http_401" and "wrong-secret" not in r.text


def test_unsaved_probe_secret_file_errors_are_stable_codes(client, env, secrets):
    r = probe(client, env, file="nope")
    assert r.status_code == 200 and not r.json()["ok"] and r.json()["error"]["code"] == "mcp.secret_file_missing"
    r = probe(client, env, file="../bob/tok")
    assert not r.json()["ok"] and r.json()["error"]["code"] == "mcp.secret_file_path"
    both = probe(client, env, value="x")
    assert both.status_code == 422 and both.json()["error"]["code"] == "mcp.secret_both"
    os.environ.pop("MCP_SECRET_FILES_DIR")
    r = probe(client, env)
    assert r.json()["error"]["code"] == "mcp.secret_file_off"


def test_unsaved_probe_never_reads_another_owners_folder(client, env, secrets):
    (secrets / "bob" / "tok").write_text("test-secret\n")
    r = probe(client, env)                                       # alice's own folder is empty
    assert r.json()["error"]["code"] == "mcp.secret_file_missing"
    r = probe(client, env, owner="bob")                          # outside alice's scope
    assert r.status_code == 403 and "test-secret" not in r.text


def test_template_test_uses_the_secret_file(client, env, secrets, monkeypatch):
    (secrets / "alice" / "tok").write_text("test-secret\n")
    from assist.mcp_client import templates
    tp = {"id": "t-file"}
    monkeypatch.setattr(templates, "get", lambda tid: tp if tid == "t-file" else None)
    monkeypatch.setattr(templates, "build", lambda t, v: {
        "url": env["url"] + "/secure/mcp", "type": "mcp",
        "auth": {"header": "Authorization", "file": "tok", "prefix": "Bearer "}})
    r = client.post("/v1/mcp/templates/t-file/test", json={"values": {}}, headers=H())
    assert r.status_code == 200 and r.json()["ok"] and "test-secret" not in r.text, r.text
