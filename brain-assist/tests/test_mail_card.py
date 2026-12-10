# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §263: the email composer card. The Send click is the person's: endpoint auth,
ownership, validation, idempotency, the undo window, caps, restart, «Help me write»
and the stored-but-refused `send_policy=auto`. himalaya is replaced by a recorder at
`himalaya.run`, so the REAL `send_raw` (and its proof check) runs."""
import json
import time

import httpx
import pytest

from assist import himalaya, mail_card, mailboxes
from assist.auth import Principal
from assist.errors import ApiError
from assist.orchestrator import Session
from assist.tools import ToolContext
from assist.tools import mail
from conftest import bearer

ERIN_BOX = himalaya.Account(name="box", email="erin@example.com", default=True, source="connector",
                            owner="erin")
ERIN_2 = himalaya.Account(name="alt", email="erin@alt.example.org", source="connector", owner="erin")
ERI_OWN = himalaya.Account(name="eri", email="assistant@example.com", source="legacy", owner="erin")
FRANK_BOX = himalaya.Account(name="fbox", email="frank@example.com", default=True, source="connector",
                             owner="frank")


class Recorder:
    def __init__(self):
        self.calls = []
        self.fail = None

    async def run(self, args, *, stdin=None, json_out=True, timeout=0, acc=None):
        if self.fail:
            raise himalaya.MailError(self.fail)
        self.calls.append({"args": list(args), "raw": (stdin or b"").decode()})
        return ""

    def sends(self):
        return [c for c in self.calls if c["args"][:2] == ["message", "send"]]

    def saves(self):
        return [c for c in self.calls if c["args"][:2] == ["message", "save"]]


@pytest.fixture
def env(fake, client, monkeypatch):
    fake.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human"},
                  {"user_id": "frank", "display_name": "Frank", "kind": "human"},
                  {"user_id": "team", "display_name": "Team", "kind": "shared"},
                  {"user_id": "bot", "display_name": "Bot", "kind": "agent"}]
    for u in ("erin", "frank", "team", "bot"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}-phone")       # a device the person signed in on
    fake.add_token("sbmcp_all", "erin", ["all"], name="service")
    fake.add_token("sbmcp_lan", "erin", ["erin"], name="lan:erin")
    # the SAME person's tokens held by tools and agents: they can read the card, they cannot send it
    for n in ("pi", "openwebui", "hermes", "code-7", "mcp-erin", "app-erin-eri-cli-terminal"):
        fake.add_token(f"sbmcp_x_{n}", "erin", ["erin"], name=n)
    rec = Recorder()
    monkeypatch.setattr(himalaya, "run", rec.run)
    boxes = {"erin": [ERIN_BOX, ERIN_2, ERI_OWN], "frank": [FRANK_BOX]}

    async def for_user(u, **_kw):
        return list(boxes.get(u, []))
    monkeypatch.setattr(mailboxes, "for_user", for_user)

    async def known(user, addr):
        return addr == "mario@example.com"
    monkeypatch.setattr(mail, "_known_sender", known)
    return rec


def _sess():
    s = Session(id="s1", user_id="erin", token_name="tok")
    s.cards = ("mail",)
    return s


def _card(person="erin", acc=ERIN_BOX, to=("mario@example.com",), body="Ci vediamo sabato."):
    return mail_card.create(person, "c1", acc, list(to), "Cena", body)


def _fields(card, **kw):
    f = {"to": card["to"], "cc": [], "subject": card["subject"], "body": card["body"]}
    f.update(kw)
    return f


def _send(client, card, tok="sbmcp_erin", mode="now", nonce=None, account="", **kw):
    return client.post(f"/v1/mail/cards/{card['id']}/send", headers=bearer(tok),
                       json={"nonce": nonce or card["nonce"], "mode": mode, "account": account,
                             "fields": _fields(card, **kw)})


def _wait(client, card, state, tok="sbmcp_erin", secs=5.0):
    end = time.time() + secs
    while time.time() < end:
        r = client.get(f"/v1/mail/cards/{card['id']}", headers=bearer(tok)).json()["card"]
        if r["state"] == state:
            return r
        time.sleep(0.05)
    raise AssertionError(f"card never reached {state}: {r['state']}")


# ── the flow ────────────────────────────────────────────────────────────────

def test_send_waits_for_the_window_then_sends_once_as_the_person(client, env):
    card = _card()
    r = _send(client, card, cc=["gianna@example.org"], subject="Cena di sabato")
    assert r.status_code == 200, r.text
    v = r.json()["card"]
    assert v["state"] == "sending" and v["undo_left_s"] > 0 and "nonce" not in json.dumps(v)
    assert env.sends() == []                                  # nothing leaves inside the window
    done = _wait(client, card, "sent")
    assert "erin@example.com" in done["result"]
    s = env.sends()
    assert len(s) == 1
    raw = s[0]["raw"]
    assert "From: erin@example.com" in raw and "To: mario@example.com" in raw
    assert "Cc: gianna@example.org" in raw and "Subject: Cena di sabato" in raw
    assert "--account" in s[0]["args"] and s[0]["args"][s[0]["args"].index("--account") + 1] == "box"


def test_double_click_sends_once(client, env):
    card = _card()
    a, b = _send(client, card), _send(client, card)
    assert a.status_code == b.status_code == 200
    assert a.json()["card"]["attempt"] == b.json()["card"]["attempt"] == 1
    _wait(client, card, "sent")
    assert _send(client, card).json()["card"]["state"] == "sent"      # a click after the end: still once
    time.sleep(0.5)
    assert len(env.sends()) == 1


def test_undo_inside_the_window_sends_nothing_and_the_card_is_editable_again(client, env, monkeypatch):
    monkeypatch.setenv("MAIL_CARD_WINDOW_S", "1.0")
    card = _card()
    _send(client, card)
    r = client.post(f"/v1/mail/cards/{card['id']}/undo", headers=bearer("sbmcp_erin"),
                    json={"nonce": card["nonce"]})
    assert r.json()["card"]["state"] == "undone" and "undo_refused" not in r.json()["card"]
    time.sleep(1.4)
    assert env.sends() == []
    # a new Send after Undo is a new attempt and goes out once
    r = _send(client, card, body="Meglio alle 9.")
    assert r.json()["card"]["attempt"] == 2
    _wait(client, card, "sent")
    assert len(env.sends()) == 1 and "Meglio alle 9." in env.sends()[0]["raw"]


def test_undo_after_the_window_is_refused_plainly(client, env):
    card = _card()
    _send(client, card)
    _wait(client, card, "sent")
    r = client.post(f"/v1/mail/cards/{card['id']}/undo", headers=bearer("sbmcp_erin"),
                    json={"nonce": card["nonce"]}).json()["card"]
    assert r["state"] == "sent" and "cannot be recalled" in r["undo_refused"]
    assert len(env.sends()) == 1


def test_unconfirmed_failure_is_unknown_and_never_retried(client, env):
    env.fail = "smtp: connection reset"
    card = _card()
    _send(client, card)
    v = _wait(client, card, "unknown")
    assert "check the Sent folder" in v["result"]
    assert _send(client, card).json()["card"]["state"] == "unknown"      # a click does not retry it
    env.fail = None
    time.sleep(0.5)
    assert env.sends() == []


def test_restart_inside_the_window_fails_closed(client, env, monkeypatch):
    monkeypatch.setenv("MAIL_CARD_WINDOW_S", "5")
    card = _card()
    _send(client, card)
    assert mail_card.recover() >= 1
    v = client.get(f"/v1/mail/cards/{card['id']}", headers=bearer("sbmcp_erin")).json()["card"]
    assert v["state"] == "draft" and "nothing was sent" in v["result"]
    monkeypatch.setenv("MAIL_CARD_WINDOW_S", "0.1")
    # the leftover timer of the dead process must not send it either
    assert env.sends() == []


def test_save_to_drafts_sends_nothing_and_is_idempotent(client, env):
    card = _card()
    r = _send(client, card, mode="draft")
    assert r.status_code == 200 and r.json()["card"]["state"] == "draft"
    _send(client, card, mode="draft")
    assert env.sends() == [] and len(env.saves()) == 1
    a = env.saves()[0]["args"]
    assert a[a.index("--folder") + 1] == "drafts" and "To: mario@example.com" in env.saves()[0]["raw"]


# ── who may click ───────────────────────────────────────────────────────────

def test_auth_and_ownership(client, env):
    card = _card()
    assert client.get(f"/v1/mail/cards/{card['id']}").status_code == 401
    # the nonce is the client's: no nonce, wrong nonce
    assert _send(client, card, nonce="0" * 32).status_code == 403
    assert client.post(f"/v1/mail/cards/{card['id']}/send", headers=bearer("sbmcp_erin"),
                       json={"mode": "now", "fields": _fields(card)}).status_code == 422
    # another person: the card does not exist for them
    assert client.get(f"/v1/mail/cards/{card['id']}", headers=bearer("sbmcp_frank")).status_code == 404
    assert _send(client, card, tok="sbmcp_frank").status_code == 404
    assert env.sends() == []


@pytest.mark.parametrize("tok", ["sbmcp_all", "sbmcp_team", "sbmcp_bot", "sbmcp_lan", "sbmcp_x_pi", "sbmcp_x_openwebui",
                                 "sbmcp_x_hermes", "sbmcp_x_code-7", "sbmcp_x_mcp-erin",
                                 "sbmcp_x_app-erin-eri-cli-terminal"])
def test_service_shared_agent_and_lan_principals_are_refused(client, env, tok):
    card = _card()
    r = _send(client, card, tok=tok)
    assert r.status_code == 403 and r.json()["error"]["code"] == "mail.person_only", r.text
    time.sleep(0.5)
    assert env.sends() == []


def test_only_the_persons_interactive_sessions_are_accepted():
    base = dict(user_id="erin", scopes=("erin",), declared_scope="erin")
    assert mail_card.interactive(Principal(token_name="web:erin", identity_source="oidc", **base))
    assert not mail_card.interactive(Principal(token_name="web:erin", identity_source="", **base))
    assert not mail_card.interactive(Principal(token_name="web:erin", identity_source="lan", **base))
    assert mail_card.interactive(Principal(token_name="app-erin-pixel-9", **base))
    assert not mail_card.interactive(Principal(token_name="app-frank-pixel-9", **base))     # another person's device name
    for n in ("pi", "hermes", "openwebui", "code-1", "app-erin", "app-erin-eri-cli-t"):
        assert not mail_card.interactive(Principal(token_name=n, **base)), n


def test_a_work_space_or_a_shared_chat_principal_is_refused():
    base = dict(user_id="erin", scopes=("erin",), token_name="web:erin", declared_scope="erin")
    for extra in ({"space": object(), "identity_source": "oidc"}, {"speaker": "erin", "identity_source": "oidc"},
                  {"identity_source": "lan"}, {}):
        with pytest.raises(ApiError) as e:
            mail_card.require_person(Principal(**base, **extra))
        assert e.value.status_code == 403
    assert mail_card.require_person(Principal(**base, identity_source="oidc")) == "erin"


def test_from_must_be_one_of_the_persons_own_mailboxes(client, env):
    card = _card()
    for acc in ("eri", "fbox", "nope"):        # ERI's own box, someone else's, unknown
        r = _send(client, card, account=acc)
        assert r.status_code == 403, (acc, r.text)
    assert env.sends() == []
    r = _send(client, card, account="alt")
    assert r.status_code == 200
    _wait(client, card, "sent")
    assert "From: erin@alt.example.org" in env.sends()[0]["raw"]


def test_a_stored_mailbox_that_is_not_the_persons_any_more_is_refused(client, env):
    card = mail_card.create("erin", "c1", ERI_OWN, ["mario@example.com"], "x", "y")   # forged/stale
    assert _send(client, card).status_code == 403
    assert env.sends() == []


# ── validation and caps ─────────────────────────────────────────────────────

@pytest.mark.parametrize("kw", [
    {"subject": "Hi\r\nBcc: evil@example.org"},
    {"subject": "Hi\nBcc: evil@example.org"},
    {"to": ["mario@example.com\nBcc: evil@example.org"]},
    {"to": ["mario@example.com", "not an address"]},
    {"cc": ["a@example.com\r\nX: y"]},
    {"to": []},
    {"body": "   "},
    {"body": "x" * (mail_card.MAX_BODY + 1)},
    {"subject": "s" * (mail_card.MAX_SUBJECT + 1)},
    {"to": [f"u{i}@example.com" for i in range(mail_card.MAX_RECIPIENTS + 1)]},
])
def test_validation_rejects_without_sending(client, env, kw):
    card = _card()
    r = _send(client, card, **kw)
    assert r.status_code == 422, r.text
    assert client.get(f"/v1/mail/cards/{card['id']}", headers=bearer("sbmcp_erin")).json()["card"]["state"] == "draft"
    time.sleep(0.4)
    assert env.sends() == []


def test_rate_limit(client, env, monkeypatch):
    monkeypatch.setenv("MAIL_CARD_SENDS_PER_MIN", "2")
    codes = []
    for i in range(3):
        c = _card(body=f"messaggio {i}")
        codes.append(_send(client, c).status_code)
    assert codes == [200, 200, 429]


def test_the_card_warns_about_new_and_external_recipients(client, env):
    card = _card(to=("mario@example.com", "stranger@evil.example.net"))
    v = client.get(f"/v1/mail/cards/{card['id']}", headers=bearer("sbmcp_erin")).json()["card"]
    w = {x["address"]: x for x in v["warnings"]}
    assert "mario@example.com" not in w                     # known and same domain: no warning
    assert w["stranger@evil.example.net"]["new"] and w["stranger@evil.example.net"]["external"]
    assert [o["name"] for o in v["from_options"]] == ["box", "alt"]       # never ERI's own mailbox
    assert "nonce" not in json.dumps(v)
    r = client.post(f"/v1/mail/cards/{card['id']}/check", headers=bearer("sbmcp_erin"),
                    json={"to": ["x@other.example.org"], "cc": []})
    assert r.json()["warnings"][0]["new"] is True


# ── «Help me write» ─────────────────────────────────────────────────────────

def _rewrite(client, card, ins="più corta", **kw):
    return client.post(f"/v1/mail/cards/{card['id']}/rewrite", headers=bearer("sbmcp_erin"),
                       json={"instruction": ins, "fields": _fields(card, **kw)})


def test_rewrite_returns_subject_and_body_only_and_never_sends(client, env, fake):
    card = _card()
    fake.llm_reply('{"subject": "Cena", "body": "Sabato?"}')
    r = _rewrite(client, card)
    assert r.status_code == 200 and r.json() == {"subject": "Cena", "body": "Sabato?"}
    user_msg = fake.llm_requests[-1]["messages"][-1]["content"]
    assert "Ci vediamo sabato." in user_msg and "untrusted" in user_msg.lower()     # the draft goes as DATA
    time.sleep(0.3)
    assert env.sends() == [] and env.saves() == []
    # the stored card is untouched until the person sends
    v = client.get(f"/v1/mail/cards/{card['id']}", headers=bearer("sbmcp_erin")).json()["card"]
    assert v["body"] == "Ci vediamo sabato." and v["to"] == ["mario@example.com"]


@pytest.mark.parametrize("reply", [
    '{"subject": "x", "body": "y", "to": ["evil@example.org"]}',      # extra key: recipients can't move
    '{"subject": "x"}', 'not json', '{"subject": "x", "body": ""}',
])
def test_rewrite_closed_schema(client, env, fake, reply):
    card = _card()
    fake.llm_reply(reply)
    assert _rewrite(client, card).status_code == 502
    assert env.sends() == []


def test_rewrite_strips_line_breaks_from_the_subject_and_caps_the_instruction(client, env, fake):
    card = _card()
    fake.llm_reply('{"subject": "A\\nBcc: evil@example.org", "body": "ok"}')
    assert "\n" not in _rewrite(client, card).json()["subject"]
    assert _rewrite(client, card, ins="x" * 2000).status_code == 422
    assert _rewrite(client, card, ins="  ").status_code == 422


# ── send_policy: stored, `auto` refused at runtime ──────────────────────────

def test_send_policy_auto_is_stored_but_never_effective(client, env):
    h = bearer("sbmcp_erin")
    r = client.get("/v1/mail/send-policy", headers=h).json()
    assert r["auto_available"] is False
    assert {m["account"]: m["policy"] for m in r["mailboxes"]} == {"box": "confirm", "alt": "confirm"}
    p = client.put("/v1/mail/send-policy", headers=h, json={"account": "box", "policy": "auto"})
    assert p.status_code == 200 and p.json()["policy"] == "auto" and p.json()["effective"] == "confirm"
    assert "not available yet" in p.json()["note"]
    assert client.put("/v1/mail/send-policy", headers=h, json={"account": "box", "policy": "yolo"}).status_code == 422
    assert client.put("/v1/mail/send-policy", headers=h, json={"account": "eri", "policy": "auto"}).status_code == 404
    assert client.put("/v1/mail/send-policy", headers=h, json={"account": "fbox", "policy": "auto"}).status_code == 404
    assert client.put("/v1/mail/send-policy", headers=bearer("sbmcp_all"),
                      json={"account": "box", "policy": "auto"}).status_code == 403
    # with `auto` stored the tool STILL only prepares a card, and says why
    ctx = ToolContext(principal=Principal("erin", ("erin",), "tok", "erin"), session=_sess(),
                      user_text="manda una mail a mario", turn_id="t1", channel={})
    ctx.conversation = {"id": "c1", "owner": "erin"}
    import asyncio
    out = asyncio.run(mail._mail_send(ctx, {"account": "box", "to": "mario@example.com", "subject": "x", "body": "y"}))
    assert out.startswith("CARD PREPARED") and "not available yet" in out
    assert env.sends() == []
    # and the click path still goes through the window
    assert mail_card.effective_policy("erin", "box") == "confirm"
    card = ctx.mail_card
    assert _send(client, card).json()["card"]["state"] == "sending"
    assert _wait(client, card, "sent")


def test_the_send_policy_has_no_environment_switch(monkeypatch):
    for v in ("MAIL_AUTO_SEND_ENABLED", "MAIL_AUTO_SEND", "MAIL_CARD_AUTO"):
        monkeypatch.setenv(v, "1")
    assert mail_card.auto_send_enabled() is False


def test_the_card_text_in_the_view_never_carries_a_nonce_for_the_model(env):
    ctx = ToolContext(principal=Principal("erin", ("erin",), "tok", "erin"), session=_sess(),
                      user_text="manda una mail a mario", turn_id="t1", channel={})
    ctx.conversation = {"id": "c1", "owner": "erin"}
    import asyncio
    out = asyncio.run(mail._mail_send(ctx, {"to": "mario@example.com", "subject": "x", "body": "y"}))
    assert ctx.mail_card["nonce"] not in out and ctx.mail_card["id"] not in out


# ── end to end: a real turn through the orchestrator ────────────────────────

def _offer_mail(monkeypatch):
    from assist.tools import REGISTRY
    mail.register_all()
    for t in mail.TOOLS:
        monkeypatch.setattr(REGISTRY[t.name], "allow", lambda p: True, raising=False)

def test_a_whole_turn_carries_the_card_to_the_client_and_never_the_nonce_to_the_model(client, env, fake, monkeypatch):
    from assist import orchestrator
    _offer_mail(monkeypatch)
    h = bearer("sbmcp_erin")
    fake.llm_reply("Ciao!")
    r = client.post("/v1/assist", json={"text": "ciao", "client": "chat"}, headers=h)
    assert r.status_code == 200, r.text
    sid, cid = r.json()["session_id"], r.json().get("conversation_id")
    orchestrator.SESSIONS[sid].cards = ("mail",)          # the web chat's hello declared it
    fake.llm_reply("", tool_calls=[("mail_send", {"account": "box", "to": "mario@example.com",
                                                   "subject": "Cena", "body": "Sabato?"})])
    fake.llm_reply("Ho preparato la mail: controllala e premi Invia.")
    r = client.post("/v1/assist", json={"text": "manda una mail a Mario per la cena", "session_id": sid,
                                        "conversation_id": cid, "client": "chat"}, headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    card = d["mail_card"]                                  # what the CLIENT gets, nonce included
    assert card["state"] == "draft" and card["nonce"] and card["id"].startswith("mc_")
    assert env.sends() == []
    # the stored assistant message gives the client id + nonce back after a reload
    msgs = client.get(f"/v1/history/conversations/{d['conversation_id']}/messages", headers=h).json()
    stored = [m for m in msgs.get("messages", msgs) if m.get("mail_card")]
    assert stored and stored[-1]["mail_card"] == {"id": card["id"], "nonce": card["nonce"]}
    # the model never saw the nonce: not in the tool result it read, not in the session history
    wire = json.dumps(fake.llm_requests[-1]["messages"])
    assert card["nonce"] not in wire and card["id"] not in wire
    assert card["nonce"] not in json.dumps(orchestrator.SESSIONS[sid].history)
    # and the card can be sent from the device that owns it, once
    r = client.post(f"/v1/mail/cards/{card['id']}/send", headers=h,
                    json={"nonce": card["nonce"], "mode": "now", "fields": _fields(card)})
    assert r.status_code == 200
    _wait(client, card, "sent")
    assert len(env.sends()) == 1


def test_a_turn_from_a_client_that_cannot_draw_the_card_makes_none(client, env, fake, monkeypatch):
    _offer_mail(monkeypatch)
    fake.llm_reply("", tool_calls=[("mail_send", {"account": "box", "to": "mario@example.com",
                                                   "subject": "Cena", "body": "Sabato?"})])
    fake.llm_reply("Apri la chat web.")
    r = client.post("/v1/assist", json={"text": "manda una mail a Mario", "client": "chat"},
                    headers=bearer("sbmcp_erin"))
    assert r.status_code == 200 and "mail_card" not in r.json() and env.sends() == []
    tool = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "cannot show the editable email card" in tool          # the tool ran and refused


def test_the_use_tool_wrapper_of_the_packs_does_not_open_a_second_door(client, env, fake, monkeypatch):
    """SPEC §180: with tool packs the model calls `use_tool(name=mail_send)`; the inner call is the same handler."""
    from assist import config, orchestrator
    monkeypatch.setenv("TOOL_PACKS", "on")
    monkeypatch.setenv("TOOL_PACKS_USERS", "erin")
    monkeypatch.delenv("TOOL_PACKS_MODE", raising=False)
    config.reset()
    _offer_mail(monkeypatch)
    h = bearer("sbmcp_erin")
    fake.llm_reply("Ciao!")
    sid = client.post("/v1/assist", json={"text": "ciao", "client": "chat"}, headers=h).json()["session_id"]
    orchestrator.SESSIONS[sid].cards = ("mail",)
    fake.llm_reply("", tool_calls=[("load_tools", {"packs": ["mail"]})])
    fake.llm_reply("", tool_calls=[("use_tool", {"name": "mail_send", "args": {
        "account": "box", "to": "mario@example.com", "subject": "Cena", "body": "Sabato?"}})])
    fake.llm_reply("Controlla la scheda e premi Invia.")
    r = client.post("/v1/assist", json={"text": "manda una mail a Mario per la cena", "session_id": sid,
                                        "client": "chat"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json().get("mail_card", {}).get("state") == "draft", r.json()
    assert env.sends() == []
    config.reset()
