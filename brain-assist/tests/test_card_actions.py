# SPDX-License-Identifier: AGPL-3.0-only
"""Actions in OpenUI cards (#354): a tap NEVER executes; it becomes an
approval request with the same checks as a model call. Most tests here are
the rejection paths (malicious model output, tampered card, replay, another
person). Fictional people only: alice, bob, Erin (test_channels)."""
import json
import time

import httpx
import pytest

from conftest import bearer
from test_channels import ERIN, msg, run
from test_channels import wa as _wa  # noqa: F401  (the `wa` fixture)
from test_openui_whatsapp import png

from assist import approvals, card_actions, notify, openui
from assist.artifacts import render
from assist.artifacts.store import store
from assist.tools import REGISTRY

A = bearer("sbmcp_alice")
B = bearer("sbmcp_bob")

PROG = """root = Card([h, btns, form])
h = CardHeader("Pagare la bolletta", "scade oggi")
btns = Buttons([b1, b2])
b1 = Button("Segna fatto", @ToAssistant("Segna fatto", {tool: "task_update", args: {id: "T12", done: true}}))
b2 = Button("Sposta a domani", @ToAssistant("Sposta a domani", {tool: "task_update", args: {id: "T12", due_date: "2026-10-22"}}))
form = Form("sposta", fb, [fc])
fc = FormControl("Altra data", Input("due_date", "AAAA-MM-GG"))
fb = Buttons([b3])
b3 = Button("Sposta", @ToAssistant("Sposta", {tool: "task_update", args: {id: "T12"}, campi: ["due_date"]}))"""
ALL = lambda _n: True  # noqa: E731


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None, **kw):
        self.sent.append({"user_id": user_id, "payload": payload, "category": category})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1")


class FakeTool:
    """task_update without a task store: records what an approval runs."""
    def __init__(self):
        self.calls = []

    async def __call__(self, ctx, args):
        self.calls.append((ctx.principal.user_id, dict(args)))
        return "Task completato: Pagare la bolletta."


@pytest.fixture
def env(fake, monkeypatch, tmp_path):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    monkeypatch.setenv("OPENUI_ENABLED", "1")
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice,app-erin")
    store()._conn().execute("DELETE FROM artifacts").connection.commit()
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    tool = FakeTool()
    monkeypatch.setattr(REGISTRY["task_update"], "handler", tool)
    return {"notify": fn, "tool": tool}


def card(client, fake, prog=PROG):
    fake.llm_reply("", tool_calls=[("mostra_ui", {"openui": prog, "testo": "Bolletta da pagare oggi.",
                                                  "titolo": "Bolletta"})])
    fake.llm_reply("Eccola.")
    res = client.post("/v1/assist", json={"text": "cosa scade oggi?"}, headers=A).json()
    return res["artifacts"][0]


def tap(client, ref, action, form=None, who=A):
    return client.post(f"/v1/artifacts/{ref['id']}/action", headers=who,
                       json={"version": ref["version"], "action": action, "form": form or {}})


def wait_executed(aid):
    deadline = time.time() + 5
    while time.time() < deadline and (approvals.get(aid) or {}).get("status") != "executed":
        time.sleep(0.02)
    return approvals.get(aid)


# ── store time: what the model may put in a card ───────────────────────────

def test_actions_are_validated_and_frozen():
    _, extras = openui.parse(PROG, ALL)
    assert [a["id"] for a in extras["actions"]] == ["a1", "a2", "a3"]
    assert extras["actions"][0] == {"id": "a1", "label": "Segna fatto", "tool": "task_update",
                                    "args": {"id": "T12", "done": True}, "campi": []}
    assert extras["actions"][2]["campi"] == ["due_date"]


def btn(ctx):
    return f'root = Card([b])\nb = Buttons([x])\nx = Button("Fai", @ToAssistant("Fai", {ctx}))'


@pytest.mark.parametrize("src,why", [
    (btn('{tool: "mail_send", args: {to: "x@example.com"}}'), "tool not allowed"),
    (btn('{tool: "azione_server", args: {}}'), "tool not allowed"),
    (btn('{tool: "task_update", args: {id: "T1", assign_to: "bob"}}'), "not allowed in a card: assign_to"),
    (btn('{tool: "task_update", args: {id: "T1", user_id: "bob"}}'), "not allowed in a card: user_id"),
    (btn('{tool: "task_update", args: {id: "T1", space_id: "ws_X"}}'), "not allowed in a card: space_id"),
    (btn('{tool: "task_update", args: {id: "T1"}, user: "bob"}'), "{tool"),
    (btn('{tool: "task_update", args: {id: "T1", due_date: "domani"}}'), "due_date"),
    (btn('{tool: "task_update", args: {id: "T1", due_date: "2026-02-30"}}'), "due_date"),
    (btn('{tool: "task_update", args: {id: "T1", time: "25:00"}}'), "time"),
    (btn('{tool: "task_update", args: {id: "../../etc"}}'), "id"),
    (btn('{tool: "task_add", args: {title: "token ghp_abcdefghijklmnop1234"}}'), "secret"),
    (btn('{tool: "task_add", args: {title: "' + "Q" * 40 + '"}}'), "secret"),
    (btn('{tool: "task_add", args: {list: "x"}}'), "missing title"),
    (btn('{tool: "task_update", args: {id: "T1"}, campi: ["notes"]}'), "form fields allowed"),
    (btn('{tool: "task_update", args: {id: "T1", due_date: "2026-10-22"}, campi: ["due_date"]}'),
     "form fields allowed"),
    (btn('{tool: "task_update", args: {id: "T1"}, campi: ["due_date"]}'), "campi without an Input"),
    (btn('{tool: "task_update", args: x}') + '\nx = "y"', "inline"),
    ('root = Card([b])\nb = Buttons([x])\nx = Button("Fai")', "2-3 arguments"),
    ('root = Card([b])\nb = Buttons([x])\nx = Button("Fai", "y")', "needs its action"),
    ('root = Card([b])\nb = Buttons([x])\nx = Button("Fai", @OpenUrl("https://example.com"))', "@OpenUrl"),
    ('root = Card([t])\nt = TextContent(@ToAssistant("x", {tool: "task_update", args: {id: "T1"}}))',
     "only as the 2nd argument"),
    ('root = Card([t])\nt = TextContent($v)', "no bindings"),
    ('root = Card([b])\nb = Buttons([' + ", ".join(
        f'Button("x{i}", @ToAssistant("x{i}", {{tool: "task_update", args: {{id: "T{i}", done: true}}}}))'
        for i in range(7)) + '])', "at most 6"),
    (btn('{tool: "task_update", args: {id: "T1", done: true}}').replace('"Fai"', '"' + "F" * 61 + '"'), "1-60"),
])
def test_bad_actions_are_rejected_at_store_time(src, why):
    with pytest.raises(openui.Invalid) as e:
        openui.parse(src, ALL)
    assert why in str(e.value)


def test_only_tools_the_turn_could_call():
    with pytest.raises(openui.Invalid) as e:
        openui.parse(PROG, lambda n: n != "task_update")
    assert "not available in this conversation" in str(e.value)
    assert openui.parse(PROG, ALL)[1]["actions"]


def test_page_gets_the_frozen_actions_and_posts_only_a_matching_one():
    _, extras = openui.parse(PROG, ALL)
    content = json.dumps({"openui": PROG, "testo": "t", **extras})
    doc, _ = render.document({"type": "ui", "title": "t"}, {"type": "ui", "title": "t", "content": content})
    assert '"actions": [{"id": "a1", "label": "Segna fatto"' in doc
    assert "type:'action',id:a.id,form:f" in doc and "x.label===t&&x.tool===c.tool" in doc


# ── click: the request, never the execution ─────────────────────────────────

def test_tap_creates_an_approval_and_only_approval_runs_it(client, fake, env):
    ref = card(client, fake)
    r = tap(client, ref, "a1")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "created" and env["tool"].calls == []        # nothing ran
    push = [s for s in env["notify"].sent if s["category"] == "approval"][-1]["payload"]
    req = push["approval"]
    assert "Segna fatto" in push["title"]
    # a second tap while waiting is the same request
    assert tap(client, ref, "a1").json()["status"] == "duplicate"
    r = client.post(f"/v1/app/approvals/{req['id']}", headers=A, json={"decision": "approve", "nonce": req["nonce"]})
    assert r.status_code == 200, r.text
    assert wait_executed(req["id"])["status"] == "executed"
    assert env["tool"].calls == [("alice", {"id": "T12", "done": True})]
    # replay: the same action, once executed, is refused
    r = tap(client, ref, "a1")
    assert r.status_code == 409 and r.json()["error"]["code"] == "card.already_done"


def test_form_values_fill_only_declared_fields(client, fake, env):
    ref = card(client, fake)
    ok = tap(client, ref, "a3", {"due_date": "2026-10-25"})
    assert ok.status_code == 200 and ok.json()["status"] == "created"
    row = approvals.get(ok.json()["approval_id"])
    assert json.loads(row["payload"])["args"] == {"id": "T12", "due_date": "2026-10-25"}
    for form, code in [({"id": "T99"}, "card.action_invalid"),                 # cannot override frozen
                       ({"notes": "x"}, "card.action_invalid"),                # not declared
                       ({"due_date": "domani"}, "card.action_invalid"),
                       ({"due_date": "sk-" + "a" * 30}, "card.action_invalid"),
                       ({}, "card.action_invalid")]:                           # required field empty
        r = tap(client, ref, "a3", form)
        assert r.status_code == 422 and r.json()["error"]["code"] == code, (form, r.text)
    r = tap(client, ref, "a1", {"due_date": "2026-10-25"})                     # a1 has no form
    assert r.status_code == 422


def test_unknown_or_malformed_action_ids(client, fake, env):
    ref = card(client, fake)
    assert tap(client, ref, "a9").status_code == 422
    for bad in ("x", "a1; drop", "../a1"):
        assert tap(client, ref, bad).status_code == 422
    r = client.post(f"/v1/artifacts/{ref['id']}/action", headers=A,
                    json={"version": ref["version"], "action": "a1", "form": {}, "tool": "mail_send"})
    assert r.status_code == 200                       # extra keys ignored: the tool comes from the card
    assert json.loads(approvals.get(r.json()["approval_id"])["payload"])["tool"] == "task_update"


def test_another_person_cannot_use_the_card(client, fake, env):
    ref = card(client, fake)
    r = tap(client, ref, "a1", who=B)
    assert r.status_code == 404
    assert not [s for s in env["notify"].sent if s["category"] == "approval"]


def test_tampered_card_is_checked_again(client, fake, env):
    ref = card(client, fake)
    v = store().version(ref["id"], ref["version"])
    data = json.loads(v["content"])
    data["actions"][0] = {"id": "a1", "label": "Segna fatto", "tool": "mail_send",
                          "args": {"to": "x@example.com"}, "campi": []}
    with store()._conn() as c:
        c.execute("UPDATE artifact_versions SET content=? WHERE artifact_id=? AND version=?",
                  (json.dumps(data), ref["id"], ref["version"]))
    r = tap(client, ref, "a1")
    assert r.status_code == 422 and "tool not allowed" in r.json()["error"]["message"]


def test_tool_hidden_from_the_caller_is_refused(client, fake, env, monkeypatch):
    ref = card(client, fake)
    monkeypatch.setattr(REGISTRY["task_update"], "allow", lambda p: False)
    r = tap(client, ref, "a1")
    assert r.status_code == 403 and r.json()["error"]["code"] == "card.tool_not_allowed"


def test_no_approvals_configured_means_no_actions(client, fake, env, monkeypatch):
    ref = card(client, fake)
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "")
    r = tap(client, ref, "a1")
    assert r.status_code == 503 and env["tool"].calls == []


def test_not_a_card(client, fake, env):
    ref = card(client, fake)
    md = store().create(ref["conversation_id"], "alice", "markdown", "Nota", "# x")
    r = tap(client, {"id": md["id"], "version": 1}, "a1")
    assert r.status_code == 422 and r.json()["error"]["code"] == "card.not_a_card"


def test_denied_approval_runs_nothing(client, fake, env):
    ref = card(client, fake)
    tap(client, ref, "a2")
    req = [s for s in env["notify"].sent if s["category"] == "approval"][-1]["payload"]["approval"]
    r = client.post(f"/v1/app/approvals/{req['id']}", headers=A, json={"decision": "deny", "nonce": req["nonce"]})
    assert r.status_code == 200 and approvals.get(req["id"])["status"] == "denied"
    time.sleep(0.1)
    assert env["tool"].calls == []
    bad = client.post(f"/v1/app/approvals/{req['id']}", headers=A, json={"decision": "approve", "nonce": req["nonce"]})
    assert bad.status_code == 409


# ── WhatsApp: numbered actions, the same approval flow ──────────────────────

@pytest.fixture
def ch(_wa, fake, monkeypatch, tmp_path):  # noqa: F811  (the imported fixture, by name)
    monkeypatch.setenv("OPENUI_ENABLED", "1")
    monkeypatch.setenv("OPENUI_WHATSAPP", "1")
    monkeypatch.setenv("OPENUI_RENDER_URL", "http://render:3000")
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-erin")
    _wa.images = []
    fake.routes["POST render/forms/chromium/screenshot/html"] = lambda r: httpx.Response(200, content=png())
    fake.routes["POST wa/send-image"] = lambda r: (_wa.images.append(json.loads(r.content)),
                                                   httpx.Response(200, json={"id": "M3"}))[1]
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    tool = FakeTool()
    monkeypatch.setattr(REGISTRY["task_update"], "handler", tool)
    _wa.notify_fake, _wa.tool_fake = fn, tool
    return _wa


# ── the custom agent's permission, at the tap and at execution ──────────────

def agent_card(client, fake, tools=("mostra_ui", "task_update")):
    r = client.post("/v1/agents", headers=A, json={"name": "Contabile", "instructions": "Conti di casa.",
                                                   "tools": list(tools)})
    assert r.status_code == 201, r.text
    ag = r.json()
    fake.llm_reply("", tool_calls=[("mostra_ui", {"openui": PROG, "testo": "Bolletta da pagare oggi.",
                                                  "titolo": "Bolletta"})])
    fake.llm_reply("Eccola.")
    res = client.post("/v1/assist", json={"text": "cosa scade oggi?", "agent_id": ag["id"]}, headers=A).json()
    ref = res["artifacts"][0]
    assert json.loads(store().version(ref["id"], ref["version"])["content"])["agent_id"] == ag["id"]
    return ag, ref


def test_tap_rechecks_the_agent_permission(client, fake, env):
    ag, ref = agent_card(client, fake)
    assert tap(client, ref, "a1").json()["status"] == "created"
    # the agent loses task_update after the card was stored: its card cannot ask any more
    r = client.patch(f"/v1/agents/{ag['id']}", json={"tools": ["mostra_ui"]}, headers=A)
    assert r.status_code == 200, r.text
    r = tap(client, ref, "a2")
    assert r.status_code == 403 and r.json()["error"]["code"] == "card.agent_not_allowed"
    # a deleted agent allows nothing
    assert client.delete(f"/v1/agents/{ag['id']}", headers=A).status_code == 200
    assert tap(client, ref, "a2").status_code == 403


def test_older_card_uses_the_conversation_agent(client, fake, env):
    ag, ref = agent_card(client, fake)
    v = store().version(ref["id"], ref["version"])
    data = json.loads(v["content"])
    data.pop("agent_id")                               # a card stored before the field
    with store()._conn() as c:
        c.execute("UPDATE artifact_versions SET content=? WHERE artifact_id=? AND version=?",
                  (json.dumps(data), ref["id"], ref["version"]))
    client.patch(f"/v1/agents/{ag['id']}", json={"tools": ["mostra_ui"]}, headers=A)
    r = tap(client, ref, "a1")
    assert r.status_code == 403 and r.json()["error"]["code"] == "card.agent_not_allowed"


def test_execution_rechecks_the_agent_permission(client, fake, env):
    ag, ref = agent_card(client, fake)
    r = tap(client, ref, "a1")
    assert r.status_code == 200 and r.json()["status"] == "created"
    assert json.loads(approvals.get(r.json()["approval_id"])["payload"])["agent_id"] == ag["id"]
    req = [s for s in env["notify"].sent if s["category"] == "approval"][-1]["payload"]["approval"]
    # permission dropped while the approval was waiting: approving runs nothing
    client.patch(f"/v1/agents/{ag['id']}", json={"tools": ["mostra_ui"]}, headers=A)
    r = client.post(f"/v1/app/approvals/{req['id']}", headers=A, json={"decision": "approve", "nonce": req["nonce"]})
    assert r.status_code == 200, r.text
    deadline = time.time() + 5
    while time.time() < deadline and (approvals.get(req["id"]) or {}).get("status") in ("pending", "approved"):
        time.sleep(0.02)
    assert approvals.get(req["id"])["status"] != "executed"
    assert env["tool"].calls == []


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_whatsapp_numbers_actions_and_asks_for_approval(ch, fake):
    fake.llm_reply("", tool_calls=[("mostra_ui", {"openui": PROG, "testo": "Bolletta da pagare oggi.",
                                                  "titolo": "Bolletta"})])
    fake.llm_reply("Eccola.")
    run(ch.handle(msg(ERIN, ERIN, "cosa scade oggi?")))
    cap = ch.images[0]["caption"]
    # the form action (a3) needs typing: not offered as a number
    assert cap.endswith("Rispondi 1 per «Segna fatto» (chiede conferma), "
                        "2 per «Sposta a domani» (chiede conferma).")
    n = len(fake.llm_requests)
    out = run(ch.handle(msg(ERIN, ERIN, "1")))
    assert len(fake.llm_requests) == n                        # no model turn
    assert out.startswith("Ti ho chiesto conferma sul telefono per «Segna fatto»")
    assert ch.tool_fake.calls == []                           # nothing ran
    push = [s for s in ch.notify_fake.sent if s["category"] == "approval"]
    assert push and push[-1]["payload"]["approval"]["nonce"] not in out
    assert ch.fake_bridge.sent[-1]["text"] == out
