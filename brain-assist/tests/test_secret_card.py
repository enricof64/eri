# SPDX-License-Identifier: AGPL-3.0-only
"""The secure setup card (docs/design/2026-11-17-conversational-setup.md §9-§14).

A CANARY (a random-looking key the test types into the card) must reach mem0-api's connect route and NOWHERE else:
not a prompt sent to the model, not a tool call or result, not a WebSocket frame, not the history, not the card
store, not a log line. Every test of the T-series that can run offline is here (T1-T3, T5, T7-T10, T12, T13).
"""
import json
import logging
import sqlite3

import httpx
import pytest

from assist import brain, secret_card
from assist.auth import Principal
from assist.errors import ApiError
from assist.orchestrator import Session
from assist.tools import ToolContext, secret_card_tool
from conftest import bearer

CANARY = "cnry-5e0b7a39c4d12f86b3a7e90d4c1f2b58"
CATALOG = {"connectors": {
    "paperless": {"key": "paperless", "label": "Paperless-ngx", "scope": "shared", "docs": "https://docs.paperless-ngx.com/",
                  "unlocks": "Scanned documents.", "testable": True,
                  "fields": [{"key": "url", "label": "Instance URL", "type": "url", "required": True, "secret": False,
                              "default": "", "placeholder": "", "help": ""},
                             {"key": "token", "label": "API token", "type": "secret", "required": True, "secret": True,
                              "default": "", "placeholder": "", "help": ""}]},
    "mealie": {"key": "mealie", "label": "Mealie", "scope": "per_user", "testable": True,
               "fields": [{"key": "url", "label": "URL", "type": "url", "required": True, "secret": False,
                           "default": "", "placeholder": "", "help": ""},
                          {"key": "token", "label": "Token", "type": "secret", "required": True, "secret": True,
                           "default": "", "placeholder": "", "help": ""}]},
}}


@pytest.fixture(autouse=True)
def _on(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_CARD", "1")
    monkeypatch.setenv("SECRET_CARD_STORE", str(tmp_path / "secret_cards.sqlite"))
    from assist import discovery
    discovery.reset()
    yield tmp_path


@pytest.fixture
def world(fake, client):
    fake.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human", "is_admin": True},
                  {"user_id": "frank", "display_name": "Frank", "kind": "human"}]
    for u in ("erin", "frank"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}-phone")
    fake.add_token("sbmcp_all", "erin", ["all"], name="service")
    fake.add_token("sbmcp_cli", "erin", ["erin"], name="app-erin-eri-cli-terminal")
    fake.add_token("sbmcp_agent", "erin", ["erin"], name="hermes")
    fake.routes["GET mem0/v1/connectors"] = lambda r: httpx.Response(200, json=CATALOG)
    fake.routes["GET mem0/v1/services/paperless"] = lambda r: httpx.Response(200, json={"config": {}})
    fake.connects = []
    fake.connect_answer = {"status": "connected", "count": 412}

    def connect(req):
        fake.connects.append((req.url.path, json.loads(req.content)))
        return httpx.Response(200, json=fake.connect_answer)
    fake.routes["POST mem0/v1/services/paperless/connect"] = connect
    fake.routes["POST mem0/v1/users/erin/services/mealie/connect"] = connect
    return fake


def _ctx(user="erin", cards=("secret",), conversation=True, channel=None):
    s = Session(id="s1", user_id=user, token_name=f"app-{user}-phone")
    s.cards = cards
    ctx = ToolContext(principal=Principal(user, (user,), f"app-{user}-phone", user), session=s,
                      user_text="connect paperless", turn_id="t1", channel=channel or {})
    ctx.conversation = {"id": "c1", "owner": user} if conversation else None
    return ctx


def _tool(ctx, **args):
    import asyncio
    return asyncio.run(secret_card_tool.handle(ctx, args))


def _save(client, card, values, tok="sbmcp_erin", nonce=None):
    return client.post(f"/v1/secret-cards/{card['id']}/save", headers=bearer(tok),
                       json={"nonce": nonce or card["nonce"], "values": values})


# ── the tool: what the model can and cannot do ──────────────────────────────

def test_tool_result_is_a_constant_and_carries_no_nonce(world):
    ctx = _ctx()
    out = _tool(ctx, connector_id="mealie", prefill={"url": "https://mealie.example"})
    assert out == secret_card_tool.SHOWN
    assert ctx.secret_card["id"].startswith("sc_") and ctx.secret_card["nonce"]
    assert ctx.secret_card["nonce"] not in out and ctx.secret_card["id"] not in out


def test_tool_refuses_secret_and_secretlooking_prefill_and_stores_nothing(world):
    ctx = _ctx()
    out = _tool(ctx, connector_id="mealie", prefill={"token": CANARY})
    assert out.startswith("Not shown") and CANARY not in out and ctx.secret_card is None    # T2
    out = _tool(ctx, connector_id="mealie", prefill={"url": "https://x.example/?api_key=" + CANARY + "0000"})
    assert out.startswith("Not shown") and CANARY not in out and ctx.secret_card is None
    assert _tool(ctx, connector_id="nope").startswith("Not shown: unknown connector")


def test_tool_needs_a_client_that_can_draw_it_and_a_real_conversation(world, monkeypatch):
    assert _tool(_ctx(cards=()), connector_id="mealie").startswith("Not shown: this chat cannot draw")
    assert _tool(_ctx(conversation=False), connector_id="mealie").startswith("Not shown: this chat cannot")
    monkeypatch.setenv("SECRET_CARD", "")
    assert _tool(_ctx(), connector_id="mealie") == "Not available."
    assert secret_card.offer(["a"], _ctx().session) == ["a"]


def test_tool_is_offered_only_with_flag_and_declared_card(world, monkeypatch):
    assert secret_card.offer(["a"], _ctx().session) == ["a", "request_connector_setup"]
    assert secret_card.offer(["a"], _ctx(cards=()).session) == ["a"]
    monkeypatch.setenv("SECRET_CARD", "0")
    assert secret_card.offer(["a"], _ctx().session) == ["a"]


def test_one_card_per_message(world):
    ctx = _ctx()
    _tool(ctx, connector_id="mealie")
    assert _tool(ctx, connector_id="mealie").startswith("Not shown: one setup card")


# ── the card: save, outcome, replay, ownership ──────────────────────────────

def _card(world, user="erin", connector="mealie"):
    ctx = _ctx(user)
    _tool(ctx, connector_id=connector)
    return ctx.secret_card


def test_save_reaches_mem0_and_only_the_outcome_comes_back(client, world):
    card = _card(world)
    r = _save(client, card, {"url": "https://mealie.example", "token": CANARY})
    assert r.status_code == 200, r.text
    v = r.json()["card"]
    assert v["state"] == "done" and v["outcome"] == {"status": "connected", "count": 412}
    assert CANARY not in r.text and "nonce" not in r.text
    [(path, body)] = world.connects
    assert path == "/v1/users/erin/services/mealie/connect" and body["config"]["token"] == CANARY
    # the stored row holds no value, and the nonce is spent
    raw = (secret_card._store())
    assert CANARY.encode() not in open(raw, "rb").read()
    assert _save(client, card, {"token": CANARY}).status_code in (403, 409)             # T7: replay
    got = client.get(f"/v1/secret-cards/{card['id']}", headers=bearer("sbmcp_erin")).json()["card"]
    assert got["state"] == "done" and CANARY not in json.dumps(got)


def test_note_for_the_model_is_built_from_the_row(client, world):
    card = _card(world)
    _save(client, card, {"url": "https://mealie.example", "token": CANARY})
    assert secret_card.note_text("erin", card["id"]) == "[setup] mealie: connected, 412 items found."
    assert secret_card.note_text("erin", card["id"]) is None                               # once
    with pytest.raises(ApiError):
        secret_card.note_text("frank", card["id"])                                          # not his card


def test_failed_check_keeps_the_card_open_then_closes_after_three(client, world):
    world.connect_answer = {"status": "auth_failed"}
    card = _card(world)
    for i in (1, 2):
        v = _save(client, card, {"token": CANARY}).json()["card"]
        assert v["state"] == "open" and v["tries"] == i and v["outcome"] == {"status": "auth_failed"}
    v = _save(client, card, {"token": CANARY}).json()["card"]
    assert v["state"] == "failed"
    assert _save(client, card, {"token": CANARY}).status_code in (403, 409)
    assert "refused the credentials" in secret_card.note_text("erin", card["id"])


def test_upstream_error_text_never_reaches_the_card(client, world):
    world.routes["POST mem0/v1/users/erin/services/mealie/connect"] = \
        lambda r: httpx.Response(500, json={"detail": "boom " + json.loads(r.content)["config"]["token"]})
    card = _card(world)
    r = _save(client, card, {"token": CANARY})
    assert r.status_code == 200 and CANARY not in r.text and r.json()["card"]["outcome"] == {"status": "failed"}


def test_wrong_nonce_other_person_agent_token_and_cli_are_refused(client, world):
    card = _card(world)
    assert _save(client, card, {"token": CANARY}, nonce="0" * 32).status_code == 403
    assert _save(client, card, {"token": CANARY}, tok="sbmcp_frank").status_code == 404    # T9: not his card
    for tok in ("sbmcp_all", "sbmcp_agent", "sbmcp_cli"):                                  # T8
        assert _save(client, card, {"token": CANARY}, tok=tok).status_code == 403, tok
    assert client.get(f"/v1/secret-cards/{card['id']}").status_code == 401
    assert not world.connects


def test_unknown_fields_and_bad_values_are_refused_without_echo(client, world):
    card = _card(world)
    for values in ({"nope": CANARY}, {"token": 12345}, {"token": CANARY * 80}, {}, "x"):
        r = _save(client, card, values)
        assert r.status_code == 422 and CANARY not in r.text, values
    r = client.post(f"/v1/secret-cards/{card['id']}/save", headers=bearer("sbmcp_erin"), content=CANARY)
    assert r.status_code == 422 and CANARY not in r.text
    assert not world.connects


def test_blank_secret_is_not_sent_so_mem0_keeps_the_stored_one(client, world):
    card = _card(world)
    _save(client, card, {"url": "https://mealie2.example", "token": ""})
    [(_, body)] = world.connects
    assert body["config"] == {"url": "https://mealie2.example"}                           # T13


def test_member_gets_a_readonly_card_for_a_shared_connector(client, world):
    card = _card(world, user="frank", connector="paperless")
    v = client.get(f"/v1/secret-cards/{card['id']}", headers=bearer("sbmcp_frank")).json()["card"]
    assert v["state"] == "readonly" and v["scope"] == "shared"                             # T10
    assert _save(client, card, {"token": CANARY}, tok="sbmcp_frank").status_code == 403
    assert not world.connects
    assert "only the administrator" in secret_card.note_text("frank", card["id"])
    admin = _card(world, connector="paperless")
    r = _save(client, admin, {"url": "https://paperless.example", "token": CANARY})
    assert r.json()["card"]["outcome"]["status"] == "connected"
    assert world.connects[-1][0] == "/v1/services/paperless/connect"


def test_expired_card_cannot_be_saved(client, world):
    card = _card(world)
    c = sqlite3.connect(secret_card._store())
    c.execute("UPDATE secret_cards SET expires=1"); c.commit(); c.close()
    assert _save(client, card, {"token": CANARY}).status_code in (403, 409)
    assert "expired" in secret_card.note_text("erin", card["id"])


def test_flag_off_means_the_routes_do_not_exist(client, world, monkeypatch):
    card = _card(world)
    monkeypatch.setenv("SECRET_CARD", "")
    assert client.get(f"/v1/secret-cards/{card['id']}", headers=bearer("sbmcp_erin")).status_code == 404


def test_view_has_schema_without_nonce_or_values(client, world):
    ctx = _ctx()
    _tool(ctx, connector_id="mealie", prefill={"url": "https://mealie.example"})
    v = client.get(f"/v1/secret-cards/{ctx.secret_card['id']}", headers=bearer("sbmcp_erin")).json()["card"]
    f = {x["key"]: x for x in v["fields"]}
    assert f["token"]["secret"] is True and "value" not in f["token"]
    assert f["url"]["value"] == "https://mealie.example"
    assert ctx.secret_card["nonce"] not in json.dumps(v)
    assert v["label"] == "Mealie" and v["scope"] == "person"


# ── end to end through a real turn: the canary never reaches the model ─────

def _until_done(ws):
    msgs = []
    while True:
        m = ws.receive()
        if m.get("bytes") is not None:
            continue
        d = json.loads(m["text"])
        msgs.append(d)
        if d["type"] in ("done", "error"):
            return msgs


def test_canary_never_reaches_the_model_the_history_the_logs_or_the_frames(client, world, caplog):
    caplog.set_level(logging.DEBUG)
    frames = []
    with client.websocket_connect("/v1/assist/ws", headers=bearer("sbmcp_erin")) as ws:
        ws.send_text(json.dumps({"type": "hello", "device_id": "t", "client": "chat", "cards": ["secret"]}))
        ready = json.loads(ws.receive_text())
        assert ready["type"] == "ready"
        # 1) the model asks for the card
        world.llm_reply("Get the token in Mealie under Profile, API tokens.",
                        tool_calls=[("request_connector_setup", {"connector_id": "mealie",
                                                                 "prefill": {"url": "https://mealie.example"}})])
        ws.send_text(json.dumps({"type": "text", "id": "t1", "text": "connect mealie at https://mealie.example"}))
        msgs = _until_done(ws)
        frames += msgs
        done = msgs[-1]
        assert done["type"] == "done" and done["secret_card"]["nonce"]
        assert "request_connector_setup" in [t["function"]["name"] for t in world.llm_requests[0]["tools"]]
        card = done["secret_card"]
        # 2) the person presses Save: this is NOT a turn, the model is not called
        calls_before = len(world.llm_requests)
        r = _save(client, card, {"url": "https://mealie.example", "token": CANARY})
        assert r.json()["card"]["outcome"] == {"status": "connected", "count": 412}
        assert len(world.llm_requests) == calls_before
        # 3) the next turn: the client names the card, the server writes the note
        world.llm_reply("Mealie is connected.")
        ws.send_text(json.dumps({"type": "text", "id": "t2", "text": "", "secret_card_id": card["id"]}))
        frames += _until_done(ws)
    last_user = [m for m in world.llm_requests[-1]["messages"] if m["role"] == "user"][-1]["content"]
    assert "[setup] mealie: connected, 412 items found." in json.dumps(last_user)
    # T1/T3/T4: the canary is in none of these
    assert CANARY not in json.dumps(world.llm_requests)
    assert CANARY not in json.dumps(frames)
    assert CANARY not in caplog.text
    for call in world.calls:
        if "/connect" in call.url.path:
            continue
        assert CANARY.encode() not in (call.content or b""), call.url.path
        assert CANARY not in str(call.url)
    from assist.history import service as history
    dump = str(history.store().execute("SELECT * FROM messages")) + str(history.store().execute("SELECT * FROM conversations"))
    assert "mealie" in dump                 # the check is not vacuous: the turn was recorded
    assert CANARY not in dump
    assert CANARY.encode() not in open(secret_card._store(), "rb").read()


def test_the_next_turn_prompt_prefix_does_not_change_when_a_card_was_shown(client, world):
    """T5: the card adds only appended turns; the cached prefix (system prompt and tools) is byte-identical."""
    with client.websocket_connect("/v1/assist/ws", headers=bearer("sbmcp_erin")) as ws:
        ws.send_text(json.dumps({"type": "hello", "device_id": "t", "client": "chat", "cards": ["secret"]}))
        ws.receive_text()
        world.llm_reply("", tool_calls=[("request_connector_setup", {"connector_id": "mealie"})])
        ws.send_text(json.dumps({"type": "text", "id": "t1", "text": "connect mealie"}))
        card = _until_done(ws)[-1]["secret_card"]
        _save(client, card, {"url": "https://mealie.example", "token": CANARY})
        world.llm_reply("ok")
        ws.send_text(json.dumps({"type": "text", "id": "t2", "text": "", "secret_card_id": card["id"]}))
        _until_done(ws)
    first, second = world.llm_requests[0], world.llm_requests[-1]
    assert first["messages"][0] == second["messages"][0]
    assert first["tools"] == second["tools"]


# ── the Settings chat: a temporary chat with a closed toolset and a memory-only card ──

def test_temporary_chat_card_lives_in_memory_only(client, world, tmp_path):
    secret_card.reset_memory()
    ctx = _ctx(conversation=False, channel={"ephemeral": True})
    assert _tool(ctx, connector_id="mealie") == secret_card_tool.SHOWN
    card = ctx.secret_card
    assert card["id"] in secret_card._VOLATILE
    import os
    if os.path.exists(secret_card._store()):
        c = sqlite3.connect(secret_card._store())
        n = c.execute("SELECT COUNT(*) FROM secret_cards").fetchone()[0] if c.execute(
            "SELECT name FROM sqlite_master WHERE name='secret_cards'").fetchone() else 0
        assert n == 0                                                       # nothing on disk
    r = _save(client, card, {"url": "https://mealie.example", "token": CANARY})
    assert r.json()["card"]["state"] == "done"
    assert not os.path.exists(secret_card._store()) or CANARY.encode() not in open(secret_card._store(), "rb").read()
    secret_card.reset_memory()
    assert client.get(f"/v1/secret-cards/{card['id']}", headers=bearer("sbmcp_erin")).status_code == 404   # gone with the process


def test_setup_chat_over_the_websocket_has_a_closed_toolset_and_a_clean_run(client, world, caplog):
    caplog.set_level(logging.DEBUG)
    secret_card.reset_memory()
    with client.websocket_connect("/v1/assist/ws", headers=bearer("sbmcp_erin")) as ws:
        ws.send_text(json.dumps({"type": "hello", "device_id": "t", "client": "chat", "ephemeral": True, "setup": True,
                                 "cards": ["secret", "mail"]}))
        ready = json.loads(ws.receive_text())
        assert ready["type"] == "ready" and ready["ephemeral"] is True and "secret_card" in ready["features"]
        world.llm_reply("", tool_calls=[("request_connector_setup", {"connector_id": "mealie"})])
        ws.send_text(json.dumps({"type": "text", "id": "t1", "text": "connect mealie"}))
        done = _until_done(ws)[-1]
        card = done["secret_card"]
        names = sorted(t["function"]["name"] for t in world.llm_requests[0]["tools"])
        assert names == ["request_connector_setup", "setup_status"]          # the WHOLE toolset
        assert "TEMPORARY" not in json.dumps(world.llm_requests[0]["messages"]) or "SETUP chat" in json.dumps(world.llm_requests[0]["messages"])
        assert _save(client, card, {"url": "https://mealie.example", "token": CANARY}).json()["card"]["state"] == "done"
        world.llm_reply("Connected.")
        ws.send_text(json.dumps({"type": "text", "id": "t2", "text": "", "secret_card_id": card["id"]}))
        _until_done(ws)
    assert "[setup] mealie: connected" in json.dumps(world.llm_requests[-1]["messages"])
    assert CANARY not in json.dumps(world.llm_requests) and CANARY not in caplog.text
    from assist.history import service as history
    assert "mealie" not in str(history.store().execute("SELECT * FROM messages"))      # nothing of the chat is saved


def test_setup_status_never_returns_a_value_and_marks_what_is_set(client, world):
    import asyncio
    out = asyncio.run(secret_card.status_text("erin"))
    assert "mealie: Mealie (personal)" in out and "paperless: Paperless-ngx (shared, administrator)" in out
    one = asyncio.run(secret_card.status_text("erin", "mealie"))
    assert "token (secret, required)" in one and "url (url, required)" in one
    assert secret_card.setup_tools(_ctx().session) == ["setup_status", "request_connector_setup"]
    assert secret_card.setup_tools(_ctx(cards=()).session) == ["setup_status"]


def test_lan_identity_gets_a_clear_refusal_not_a_card(world):
    """Quickstart install: the owner chats through the LAN identity, which is refused for secrets (SPEC §838.2).
    The tool must say what to do instead (dashboard form / auth profile), and must not draw a card."""
    ctx = _ctx()
    ctx.principal = Principal("erin", ("erin",), "lan:erin", "erin", identity_source="lan")
    out = _tool(ctx, connector_id="paperless")
    assert out.startswith("Not shown") and "Connected modules" in out and "auth" in out
    assert ctx.secret_card is None
    ctx2 = _ctx()
    ctx2.principal = Principal("erin", ("erin",), "web:erin", "erin", identity_source="lan")
    assert _tool(ctx2, connector_id="paperless").startswith("Not shown: this install has no sign-in")
