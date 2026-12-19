# SPDX-License-Identifier: MPL-2.0
"""Notifications per app and approvals in context (SPEC §4.A.3, §26.3).

- each app (Second Brain, ERI Chat, ERI Note) has its own push registration;
  a notification goes to the app it belongs to, with Second Brain as fallback;
- an approval asked from a conversation the user is looking at is shown IN
  that conversation (no push) when that client can approve; when the client
  goes away the push is sent then; a client that cannot approve (the web
  chat) still sees the card, and the phone gets the push;
- texts: never a raw «{}», and outcomes in plain words, not JSON.

All data is fictional.
"""
import asyncio
import json
import os

import httpx
import pytest

from assist import approvals, notify, push, turns
from assist.auth import Principal
from assist.tools import ToolContext, ops_azione, REGISTRY

ALICE = Principal("alice", ("alice",), "app-alice", "alice", display_name="Alice")
ALICE_WEB = Principal("alice", ("alice",), "web-alice", "alice", display_name="Alice")
KEY = bytes(range(32))


# ── helpers ─────────────────────────────────────────────────────────────────

class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None):
        self.sent.append({"user": user_id, "payload": payload, "category": category,
                          "source": source, "app": app})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1", app=app or "brain")


class FakeConn:
    """A WebSocket client as approvals.py sees it (ws.Conn duck type)."""

    def __init__(self, p, conversation_id=None, session_id="s-1"):
        self.p = p
        self.conversation_id = conversation_id
        self.run = None
        self.sess = type("S", (), {"id": session_id, "conversation_id": conversation_id})()
        self.viewing = True
        self.shown_approvals = set()
        self.sent = []

    async def send(self, obj):
        self.sent.append(obj)


@pytest.fixture
def env(tmp_path, monkeypatch):
    kf = tmp_path / "approval.key"
    kf.write_text(KEY.hex())
    os.chmod(kf, 0o600)
    monkeypatch.setenv("OPS_APPROVAL_KEY_FILE", str(kf))
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    monkeypatch.setenv("OPS_OWNERS", "alice")
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.delenv("OPS_TOKENS", raising=False)
    push.reset()
    turns.reset()
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    yield {"notify": fn, "tmp": tmp_path}
    turns.reset()
    push.reset()


def regs(tmp_path, *items):
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": list(items)}))
    push.reset()


def reg(app=None, device="phone-1", ep="upAlice1", token="app-alice"):
    r = {"user_id": "alice", "device_id": device, "instance": "", "updated": 1, "created": 1,
         "failures": 0, "endpoint": f"https://ntfy.example.com/{ep}?up=1", "token_name": token}
    if app:
        r["app"] = app
    return r


def run(coro):
    return asyncio.run(coro)


# ── push: one registration per app ─────────────────────────────────────────

def test_send_push_goes_to_the_app_and_falls_back_to_second_brain(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("PUSH_ENCRYPT", "0")
    seen = []
    for ep in ("upBrain1", "upChat1"):
        fake.routes[f"POST ntfy.example.com/{ep}"] = (
            lambda ep: lambda req: (seen.append((ep, json.loads(req.content))), httpx.Response(200))[1])(ep)
    regs(tmp_path, reg(None, ep="upBrain1"), reg("chat", ep="upChat1"))
    r = run(push.send_push("alice", {"title": "ERI ha risposto", "body": "ok"}, app="chat"))
    assert r["sent"] == 1 and r["app"] == "chat" and not r["app_fallback"]
    assert [s[0] for s in seen] == ["upChat1"] and seen[0][1]["app"] == "chat"
    seen.clear()
    r = run(push.send_push("alice", {"title": "Allarme", "body": "disco"}))
    assert [s[0] for s in seen] == ["upBrain1"] and r["app"] == "brain"
    # ERI Note has no registration: Second Brain gets it
    seen.clear()
    r = run(push.send_push("alice", {"title": "Conflitto", "body": "nota"}, app="notes"))
    assert r["app"] == "brain" and r["app_fallback"] and [s[0] for s in seen] == ["upBrain1"]
    push.reset()


def test_registration_of_one_app_does_not_replace_another(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    push.reset()
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    h = {"Authorization": "Bearer sbmcp_alice"}
    keys = {}
    r = client.post("/v1/app/push/register", headers=h, json={
        "endpoint": "https://ntfy.example.com/upBrainX?up=1", "device_id": "phone-1", **keys})
    assert r.status_code == 200 and r.json()["registration"]["app"] == "brain"
    r = client.post("/v1/app/push/register", headers=h, json={
        "endpoint": "https://ntfy.example.com/upChatX?up=1", "device_id": "phone-1", "app": "chat"})
    assert r.status_code == 200 and r.json()["replaced"] == 0
    apps = sorted(x["app"] for x in client.get("/v1/app/push/register", headers=h).json()["registrations"])
    assert apps == ["brain", "chat"]
    # status per app
    assert client.get("/v1/app/push/status", headers=h,
                      params={"device_id": "phone-1", "app": "chat"}).json()["registered"]
    assert client.get("/v1/app/push/status", headers=h,
                      params={"device_id": "phone-1", "app": "notes"}).json()["registered"] is False
    # `client` is a synonym, unknown apps are refused
    assert client.post("/v1/app/push/register", headers=h, json={
        "endpoint": "https://ntfy.example.com/upNoteX?up=1", "device_id": "phone-1",
        "client": "notes"}).status_code == 200
    assert client.post("/v1/app/push/register", headers=h, json={
        "endpoint": "https://ntfy.example.com/upZ?up=1", "device_id": "phone-1",
        "app": "browser"}).status_code == 422
    # unregistering ERI Chat leaves the others
    r = client.request("DELETE", "/v1/app/push/register", headers=h,
                       json={"device_id": "phone-1", "app": "chat"})
    assert r.json()["removed"] == 1
    apps = sorted(x["app"] for x in client.get("/v1/app/push/register", headers=h).json()["registrations"])
    assert apps == ["brain", "notes"]
    push.reset()


@pytest.mark.parametrize("payload,source,app", [
    ({"deep_link": "brain://chat/c1"}, "chat_turn", "chat"),
    ({"deep_link": "brain://code/s1"}, "eri-code", "chat"),
    ({"deep_link": "brain://today"}, "job:briefing", "brain"),
    ({}, "push:infra", "brain"),
    ({"app": "notes"}, "server", "notes"),
])
def test_target_app_from_origin(payload, source, app):
    assert notify.target_app(payload, source) == app


def test_notify_passes_the_app_to_push(monkeypatch):
    calls = []

    async def fake_send(uid, payload, device_id=None, app=None, fallback=True):
        calls.append(app)
        return {"sent": 1, "failed": 0, "results": [{"ok": True}], "app": app, "app_fallback": False}
    monkeypatch.setattr(push, "send_push", fake_send)
    res = run(notify.notify(
        "alice", {"title": "ERI ha risposto", "body": "ciao", "deep_link": "brain://chat/c1"},
        channel="push", category="message", source="chat_turn"))
    assert res.delivered and res.app == "chat" and calls == ["chat"]


# ── approvals: which app ────────────────────────────────────────────────────

@pytest.mark.parametrize("kind,channel,app", [
    # SPEC §769: every approval is ERI Chat's, server actions and MCP tools included
    ("ops", {"client": "chat"}, "chat"),
    ("ops", {"client": "assist"}, "chat"),
    ("mcp", {"client": "chat"}, "chat"),
    ("mcp", {"client": "assist"}, "chat"),
    ("code", {"channel": "code"}, "chat"),
    ("mcp", {"channel": "whatsapp"}, "chat"),
])
def test_origin_app(kind, channel, app):
    assert approvals.origin_app(kind, channel) == app


@pytest.mark.parametrize("kind,channel,app", [
    ("ops", {"client": "chat"}, "brain"),              # server actions: always Second Brain
    ("mcp", {"client": "chat"}, "chat"),
    ("mcp", {"client": "assist"}, "brain"),
    ("code", {"channel": "code"}, "chat"),
    ("mcp", {"channel": "whatsapp"}, "brain"),
])
def test_origin_app_legacy_rollback(kind, channel, app, monkeypatch):
    monkeypatch.setenv("NOTIFY_OWNERSHIP", "legacy")
    assert approvals.origin_app(kind, channel) == app


def test_chat_approval_goes_to_eri_chat_only_if_its_token_can_approve(env):
    approvals.register_executor("demo", _demo_executor)
    tmp = env["tmp"]
    # ERI Chat registered with a token that is NOT an approver: Second Brain
    regs(tmp, reg(None, ep="upB"), reg("chat", ep="upC", device="phone-1", token="chat-alice"))
    res = run(approvals.create_custom(ALICE, {"client": "chat", "conversation_id": "c-9"}, "s-1",
                                      "demo", "demo", "x", "fare una prova", {"n": 1},
                                      "ERI vuole fare una prova", "Scade fra 2 min.", "mcp"))
    assert res["status"] == "created" and env["notify"].sent[-1]["app"] == "brain"
    # now ERI Chat's token is an approver too
    os.environ["OPS_APPROVER_TOKENS"] = "app-alice,chat-alice"
    res = run(approvals.create_custom(ALICE, {"client": "chat", "conversation_id": "c-9"}, "s-1",
                                      "demo", "demo", "y", "fare un'altra prova", {"n": 2},
                                      "ERI vuole fare un'altra prova", "Scade fra 2 min.", "mcp"))
    assert res["status"] == "created" and env["notify"].sent[-1]["app"] == "chat"


def test_mcp_approval_from_anywhere_goes_to_chat_when_a_chat_phone_can_approve(env):
    """SPEC §769: an MCP approval asked from the assistant (not from a chat) used to land in Second
    Brain. Now Chat owns every approval; the token check keeps Approva from answering 403."""
    approvals.register_executor("demo", _demo_executor)
    tmp = env["tmp"]
    regs(tmp, reg(None, ep="upB"), reg("chat", ep="upC", device="phone-1", token="chat-alice"))
    os.environ["OPS_APPROVER_TOKENS"] = "app-alice"            # Chat's token cannot approve: Second Brain
    res = run(approvals.create_custom(ALICE, {"client": "assist"}, "s-1", "demo", "demo", "x",
                                      "fare una prova", {"n": 1}, "ERI vuole fare una prova", "Scade fra 2 min.", "mcp"))
    assert res["status"] == "created" and env["notify"].sent[-1]["app"] == "brain"
    os.environ["OPS_APPROVER_TOKENS"] = "app-alice,chat-alice"  # now it can
    res = run(approvals.create_custom(ALICE, {"client": "assist"}, "s-1", "demo", "demo", "y",
                                      "fare un'altra prova", {"n": 2}, "ERI vuole fare un'altra prova", "Scade fra 2 min.", "mcp"))
    assert res["status"] == "created" and env["notify"].sent[-1]["app"] == "chat"


async def _demo_executor(row):
    return True, "Fatto: prova", json.dumps({"importati": 2, "saltati": [],
                                             "film": [{"title": "Film Uno"}, {"title": "Film Due"}]})


# ── approvals in context ────────────────────────────────────────────────────

def test_viewer_that_can_approve_gets_the_card_and_no_push(env):
    approvals.register_executor("demo", _demo_executor)
    conn = FakeConn(ALICE, "c-1")
    turns.add_conn(conn)
    res = run(approvals.create_custom(ALICE, {"client": "chat", "conversation_id": "c-1",
                                              "agent": "ERI media"}, "s-1", "demo", "demo", "x",
                                      "usare «Importa» su Libreria", {"film": 4},
                                      "ERI media vuole usare «Importa» su Libreria", "film: 4", "mcp",
                                      params={"film": 4}))
    assert res["status"] == "created" and res.get("inline") is True
    assert env["notify"].sent == []                       # no push
    ev = conn.sent[-1]
    assert ev["type"] == "approval_request" and ev["conversation_id"] == "c-1"
    a = ev["approval"]
    assert a["can_approve"] and len(a["nonce"]) == 32 and a["agent"] == "ERI media"
    assert a["params"] == {"film": 4} and a["params_text"] == "film: 4"
    assert a["title"].startswith("ERI media vuole")
    # Deny from the card: the outcome shows in the chat, still no push
    run(approvals.decide(ALICE, a["id"], "deny", a["nonce"]))
    up = conn.sent[-1]
    assert up["type"] == "approval_update" and up["approval"]["status"] == "denied"
    assert env["notify"].sent == []
    turns.drop_conn(conn)


def test_viewer_leaving_sends_the_push_then(env):
    approvals.register_executor("demo", _demo_executor)
    conn = FakeConn(ALICE, "c-2")
    turns.add_conn(conn)
    res = run(approvals.create_custom(ALICE, {"client": "chat", "conversation_id": "c-2"}, "s-1",
                                      "demo", "demo", "x", "fare una prova", {}, "ERI vuole fare una prova",
                                      "Scade fra 2 min.", "mcp"))
    aid = res["row"]["id"]
    assert env["notify"].sent == [] and aid in conn.shown_approvals
    # app to background: `view {visible:false}`
    conn.viewing = False
    run(approvals.viewer_changed(conn))
    sent = env["notify"].sent[-1]
    assert sent["payload"]["type"] == "approval" and sent["payload"]["approval"]["id"] == aid
    assert sent["source"] == "approval_deferred"
    assert approvals.get(aid)["pushed"] == 1
    # coming back and leaving again does not push twice
    conn.viewing = True
    run(approvals.replay_pending(conn))
    assert conn.sent[-1]["type"] == "approval_request" and conn.sent[-1]["replay"]
    conn.viewing = False
    run(approvals.viewer_changed(conn))
    assert len(env["notify"].sent) == 1
    turns.drop_conn(conn)


def test_web_viewer_sees_the_card_without_nonce_and_the_phone_gets_the_push(env):
    approvals.register_executor("demo", _demo_executor)
    web = FakeConn(ALICE_WEB, "c-3")                 # web token: not an approver
    turns.add_conn(web)
    res = run(approvals.create_custom(ALICE, {"client": "chat", "conversation_id": "c-3"}, "s-1",
                                      "demo", "demo", "x", "fare una prova", {}, "ERI vuole fare una prova",
                                      "Scade fra 2 min.", "mcp"))
    assert res["status"] == "created" and not res.get("inline")
    a = web.sent[-1]["approval"]
    assert a["can_approve"] is False and "nonce" not in a
    assert env["notify"].sent[-1]["payload"]["type"] == "approval"
    turns.drop_conn(web)


def test_viewer_of_another_conversation_is_not_a_viewer(env):
    approvals.register_executor("demo", _demo_executor)
    other = FakeConn(ALICE, "c-other", session_id="s-other")
    turns.add_conn(other)
    run(approvals.create_custom(ALICE, {"client": "chat", "conversation_id": "c-4"}, "s-1",
                                "demo", "demo", "x", "fare una prova", {}, "t", "b", "mcp"))
    assert other.sent == [] and env["notify"].sent
    turns.drop_conn(other)


def test_assist_pill_without_conversation_matches_by_session(env):
    approvals.register_executor("demo", _demo_executor)
    pill = FakeConn(ALICE, None, session_id="s-pill")
    turns.add_conn(pill)
    res = run(approvals.create_custom(ALICE, {"client": "assist"}, "s-pill", "demo", "demo", "x",
                                      "fare una prova", {}, "t", "b", "mcp"))
    assert res.get("inline") and pill.sent[-1]["type"] == "approval_request"
    turns.drop_conn(pill)


def test_executed_outcome_is_human(env):
    approvals.register_executor("demo", _demo_executor)
    conn = FakeConn(ALICE, "c-5")
    turns.add_conn(conn)
    res = run(approvals.create_custom(ALICE, {"client": "chat", "conversation_id": "c-5"}, "s-1",
                                      "demo", "demo", "x", "importare", {}, "t", "b", "mcp"))
    a = conn.sent[-1]["approval"]
    run(approvals.decide(ALICE, a["id"], "approve", a["nonce"]))
    run(approvals.drain())
    up = conn.sent[-1]
    assert up["type"] == "approval_update" and up["approval"]["status"] == "executed"
    assert up["approval"]["summary"] == "Importati: 2 · Film: 2 (Film Uno, Film Due)"
    pub = approvals.public(approvals.get(res["row"]["id"]))
    assert pub["summary"] == up["approval"]["summary"] and pub["result"].startswith("{")   # raw kept for details
    turns.drop_conn(conn)


# ── texts ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,out", [
    ('{"summary": "Importati 4 film", "importati": 4}', "Importati 4 film"),
    ('{"importati": 4, "saltati": [], "film": [{"title": "A"}, {"title": "B"}]}',
     "Importati: 4 · Film: 2 (A, B)"),
    ('[{"name": "uno"}, {"name": "due"}]', "2 elementi: uno, due"),
    ("[Libreria · importa]\n{\"ok\": false, \"error\": \"disco pieno\"}", "non riuscito · Error: disco pieno"),
    ('{"importati": 4, "film": [', ""),                  # truncated JSON: nothing raw
    ("Riavviato in 3 s.", "Riavviato in 3 s."),
    (None, ""),
])
def test_summarize(raw, out):
    assert approvals.summarize(raw) == out


def test_params_text_hides_empty_params():
    assert approvals.params_text({}) == ""
    assert approvals.params_text(None) == ""
    assert approvals.params_text({"film_ids": [1, 2], "dry_run": None}) == "film ids: [1, 2]"


def test_mcp_texts_have_no_raw_braces():
    from assist.mcp_client.texts import t
    body = t("approval_body", mins=2)
    assert "{}" not in body and "Parameters" not in body
    assert t("approval_title", assistant="ERI media", label="use «Import» in Library") \
        == "ERI media wants to use «Import» in Library"


def test_ops_tool_reports_inline(env, monkeypatch):
    had = ops_azione.TOOL_NAME in REGISTRY
    ops_azione.register_all()
    sess = type("S", (), {"id": "s-7", "conversation_id": "c-7", "client": "chat"})()
    conn = FakeConn(ALICE, "c-7", session_id="s-7")
    turns.add_conn(conn)
    ctx = ToolContext(principal=ALICE, session=sess, channel={})
    ctx.conversation = {"id": "c-7", "owner": "alice"}
    text = run(ops_azione._azione_server(ctx, {"verbo": "restart", "argomento": "litellm"}))
    assert "appeared in this conversation" in text and env["notify"].sent == []
    a = conn.sent[-1]["approval"]
    assert a["kind"] == "ops" and a["can_approve"] and a["title"] == "ERI vuole riavviare litellm"
    turns.drop_conn(conn)
    if not had:
        REGISTRY.pop(ops_azione.TOOL_NAME, None)


# ── the WebSocket tells the server what is on screen ───────────────────────

def test_ws_view_message_updates_viewers(client, fake):
    turns.reset()
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    with client.websocket_connect("/v1/assist/ws", headers={"Authorization": "Bearer sbmcp_e"}) as ws:
        ws.send_text(json.dumps({"type": "hello", "device_id": "t", "client": "chat", "tts": False}))
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_text(json.dumps({"type": "view", "conversation_id": "c-ws", "visible": True}))
        ws.send_text(json.dumps({"type": "ping"}))
        assert json.loads(ws.receive_text())["type"] == "pong"
        assert len(turns.viewers("erin", "c-ws")) == 1
        assert turns.viewers("erin", "c-other") == []
        ws.send_text(json.dumps({"type": "view", "visible": False}))
        ws.send_text(json.dumps({"type": "ping"}))
        assert json.loads(ws.receive_text())["type"] == "pong"
        assert turns.viewers("erin", "c-ws") == []
    assert turns.viewers("erin", "c-ws") == []


# ── a card pushed while the client was away comes back with it (2026-12-11) ──

def test_view_visible_again_replays_cards_asked_while_away(env):
    from assist.voice import ws
    approvals.register_executor("demo", _demo_executor)
    conn = FakeConn(ALICE, "c-9")
    conn.sess.ephemeral = False
    turns.add_conn(conn)
    conn.viewing = False                      # `view {visible:false}`: the app went to the background
    res = run(approvals.create_custom(ALICE, {"client": "chat", "conversation_id": "c-9"}, "s-1",
                                      "demo", "demo", "x", "fare una prova", {}, "ERI vuole fare una prova",
                                      "Scade fra 2 min.", "mcp"))
    assert not res.get("inline") and conn.sent == []          # pushed, no card in the chat
    # back on screen, SAME conversation: the card must arrive on this socket
    run(ws.dispatch(conn, {"type": "view", "conversation_id": "c-9", "visible": True}))
    cards = [e for e in conn.sent if e["type"] == "approval_request"]
    assert len(cards) == 1 and cards[0]["replay"] and cards[0]["approval"]["can_approve"]
    # a view that changes nothing does not resend
    run(ws.dispatch(conn, {"type": "view", "conversation_id": "c-9", "visible": True}))
    assert len([e for e in conn.sent if e["type"] == "approval_request"]) == 1
    turns.drop_conn(conn)


def test_send_after_being_away_replays_pending_cards(env):
    from assist.voice import ws

    async def go(conn):
        ws._switch_conversation(conn, {"conversation_id": "c-9"})
        await asyncio.gather(*list(ws._REPLAYS))

    approvals.register_executor("demo", _demo_executor)
    conn = FakeConn(ALICE, "c-9")
    turns.add_conn(conn)
    conn.viewing = False
    run(approvals.create_custom(ALICE, {"client": "chat", "conversation_id": "c-9"}, "s-1",
                                "demo", "demo", "x", "fare una prova", {}, "ERI vuole fare una prova",
                                "Scade fra 2 min.", "mcp"))
    run(go(conn))
    assert conn.viewing and [e["type"] for e in conn.sent] == ["approval_request"]
    turns.drop_conn(conn)
