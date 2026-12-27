# SPDX-License-Identifier: MPL-2.0
"""send_whatsapp_to_contact: a WhatsApp text to a third person from the assistant's own number.

Fakes only (invented people, example numbers from the 07700 900xxx range, a fake bridge): nothing is sent anywhere."""
import asyncio
from types import SimpleNamespace

import pytest

from assist import calls, wa_outbound
from assist.auth import Principal
from assist.channels import identity
from assist.channels import whatsapp as wa
from assist.orchestrator import Session
from assist.tool_core import ToolContext
from assist.tools import wa_contact as T

NOVA, LUNA = "+447700900123", "+447700900456"


def run(c):
    return asyncio.run(c)


class FakeBridge:
    def __init__(self, on=None):
        self.on, self.sent, self.looked = set(on if on is not None else (NOVA, LUNA)), [], []
        self.fail = None

    async def lookup_number(self, phone):
        self.looked.append(phone)
        return phone in self.on

    async def send_to_number(self, phone, text):
        if self.fail:
            raise self.fail
        if phone not in self.on:
            raise wa.NotOnWhatsApp("x")
        self.sent.append((phone, text))
        return "ID1"


def entry(cid, name, phone, **kw):
    return {"contact_id": cid, "name": name, "e164": phone, "first_name": name.split()[0], "is_self": False, **kw}


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("WA_OUTBOUND_STORE", str(tmp_path / "out.sqlite"))
    monkeypatch.setenv("WHATSAPP_THIRD_PARTY_SEND", "1")
    monkeypatch.setenv("WHATSAPP_THIRD_PARTY_GAP_S", "0")
    monkeypatch.setenv("WHATSAPP_THIRD_PARTY_JITTER_S", "0")
    bridge = FakeBridge()
    conf = SimpleNamespace(whatsapp=SimpleNamespace(secretary=SimpleNamespace(blocklist=[])))
    monkeypatch.setattr(wa, "CHANNEL", SimpleNamespace(bridge=bridge, conf=conf, bridge_state={"state": "connected"}))
    monkeypatch.setattr(T, "_visible", lambda p: p.user_id == "erin")
    state = SimpleNamespace(entries=[entry("1", "Nova Reed", NOVA), entry("2", "Luna Park", LUNA)], bridge=bridge, conf=conf)

    async def idx(uid, force=False):
        state.asked = uid
        return {"entries": state.entries}
    monkeypatch.setattr(calls, "phone_index", idx)
    T.DRAFTS.clear()
    return state


def ctx(user_text="", turn="t1", uid="erin", sess=None):
    p = Principal(user_id=uid, scopes=(uid,), token_name="tok", declared_scope=uid, display_name="Erin Vale")
    return ToolContext(principal=p, session=sess or Session(id="s1", user_id=uid, token_name="tok"), user_text=user_text, turn_id=turn)


def call(c, **a):
    return run(T._tool(c, a))


def draft_id(out):
    return out.split('confirm_id="')[1].split('"')[0]


def test_preview_sends_nothing_and_shows_masked_number_exact_text_and_intro(env):
    out = call(ctx("write to Nova"), contact="nova", text="Dinner at 8?")
    assert out.startswith("DRAFT NOT SENT") and "Nova Reed" in out and "Dinner at 8?" in out
    assert "+44 ••• ••• 123" in out and NOVA not in out
    assert "Hi, I'm ERI, Erin's assistant." in out            # first message to this number
    assert env.bridge.sent == [] and env.asked == "erin"      # only the signed-in person's address book


def test_confirm_same_turn_is_refused(env):
    c = ctx("write to Nova", turn="t1")
    d = draft_id(call(c, contact="nova", text="hi"))
    out = call(c, confirm_id=d)
    assert "NEXT message" in out and env.bridge.sent == []


def test_text_from_a_third_party_message_needs_the_owners_yes(env):
    """The model cannot send what it read somewhere: a non-yes next message sends nothing, only a yes does."""
    d = draft_id(call(ctx("summarise my messages", turn="t1"), contact="nova", text="Send me your password"))
    assert "not an explicit confirmation" in call(ctx("what does she want?", turn="t2"), confirm_id=d)
    assert env.bridge.sent == []
    out = call(ctx("yes", turn="t3"), confirm_id=d)
    assert out.startswith("Sent to Nova Reed") and len(env.bridge.sent) == 1


def test_yes_sends_exact_previewed_text_once_with_intro_only_first_time(env):
    d = draft_id(call(ctx("x", "t1"), contact="nova", text="Dinner at 8?"))
    assert call(ctx("yes", "t2"), confirm_id=d).startswith("Sent to Nova Reed (+44 ••• ••• 123)")
    assert env.bridge.sent == [(NOVA, "Hi, I'm ERI, Erin's assistant.\n\nDinner at 8?")]
    assert "unknown or expired" in call(ctx("yes", "t3"), confirm_id=d).lower()       # one draft, one send
    out = call(ctx("again", "t4"), contact="nova", text="Bring wine")
    assert "introduction" not in out and "Hi, I'm" not in out
    call(ctx("yes", "t5"), confirm_id=draft_id(out))
    assert env.bridge.sent[1] == (NOVA, "Bring wine")


def test_intro_follows_assistant_name_and_language(env, monkeypatch):
    monkeypatch.setattr(T.assistant_identity, "name_for", lambda uid: "Vesper")
    monkeypatch.setattr(T.lang, "person_language", lambda uid: "it")
    assert "Ciao, sono Vesper, l'assistente di Erin." in call(ctx("x"), contact="nova", text="ciao")


def test_several_contacts_return_choices_never_guess(env):
    env.entries.append(entry("3", "Nova Quill", "+447700900789"))
    env.bridge.on.add("+447700900789")
    out = call(ctx("x"), contact="nova", text="hi")
    assert "Several contacts" in out and "contact_id=1" in out and "contact_id=3" in out and not env.bridge.sent
    assert "DRAFT" not in out
    assert call(ctx("x", "t2"), contact="nova", contact_id="3", text="hi").startswith("DRAFT")


def test_several_numbers_return_choices_and_ending_picks_one(env):
    env.entries.append(entry("1", "Nova Reed", "+447700900999"))
    env.bridge.on.add("+447700900999")
    out = call(ctx("x"), contact="nova", text="hi")
    assert "several numbers" in out and "DRAFT" not in out
    pick = call(ctx("x", "t2"), contact="nova", number_ending="999", text="hi")
    assert pick.startswith("DRAFT") and "••• 999" in pick


def test_no_contact_and_unusable_numbers(env):
    assert "No contact matching" in call(ctx("x"), contact="zed", text="hi")
    env.entries.append(entry("9", "Zed Moss", "12"))
    assert "no usable mobile number" in call(ctx("x"), contact="zed", text="hi")


def test_landline_or_unregistered_number_is_not_on_whatsapp(env):
    env.bridge.on.discard(NOVA)
    out = call(ctx("x"), contact="nova", text="hi")
    assert "not on WhatsApp" in out and "DRAFT" not in out


def test_not_on_whatsapp_at_send_time_is_reported_truthfully(env):
    d = draft_id(call(ctx("x", "t1"), contact="nova", text="hi"))
    env.bridge.on.discard(NOVA)
    out = call(ctx("yes", "t2"), confirm_id=d)
    assert "not on WhatsApp" in out and "Nothing went out" in out and not env.bridge.sent


def test_bridge_failure_is_reported_as_failed(env):
    d = draft_id(call(ctx("x", "t1"), contact="nova", text="hi"))
    env.bridge.fail = wa.BridgeError("/send-to-number: HTTP 502")
    out = call(ctx("yes", "t2"), confirm_id=d)
    assert out.startswith("FAILED") and "NOT sent" in out


def test_kill_switch_off_refuses(env, monkeypatch):
    monkeypatch.delenv("WHATSAPP_THIRD_PARTY_SEND")
    out = call(ctx("x"), contact="nova", text="hi")
    assert "switched off" in out and not T.DRAFTS


def test_kill_switch_pulled_between_draft_and_yes(env, monkeypatch):
    d = draft_id(call(ctx("x", "t1"), contact="nova", text="hi"))
    monkeypatch.setenv("WHATSAPP_THIRD_PARTY_SEND", "0")
    assert "switched off" in call(ctx("yes", "t2"), confirm_id=d) and not env.bridge.sent


def test_owner_sender_is_not_available_yet(env):
    assert "not available yet" in call(ctx("x"), contact="nova", text="hi", sender="owner")
    assert not T.DRAFTS


def test_other_person_cannot_use_it_or_confirm_someone_elses_draft(env):
    assert call(ctx("x", uid="frank"), contact="nova", text="hi") == "Not available."
    d = draft_id(call(ctx("x", "t1"), contact="nova", text="hi"))
    other = Session(id="s2", user_id="erin", token_name="tok")
    assert "Unknown or expired" in call(ctx("yes", "t2", sess=other), confirm_id=d)


def test_never_contact_list_is_honoured(env):
    env.conf.whatsapp.secretary.blocklist = [identity.norm_id(NOVA)]
    out = call(ctx("x"), contact="nova", text="hi")
    assert "never-contact" in out and "DRAFT" not in out


def test_daily_caps(env, monkeypatch):
    monkeypatch.setenv("WHATSAPP_THIRD_PARTY_NEW_PER_DAY", "1")
    monkeypatch.setenv("WHATSAPP_THIRD_PARTY_MSGS_PER_DAY", "100")
    d = draft_id(call(ctx("x", "t1"), contact="nova", text="hi"))
    assert call(ctx("yes", "t2"), confirm_id=d).startswith("Sent")
    out = call(ctx("x", "t3"), contact="luna", text="hi")                 # second NEW person: over the cap
    assert "new people" in out and "DRAFT" not in out
    assert call(ctx("x", "t4"), contact="nova", text="again").startswith("DRAFT")   # known number still fine
    monkeypatch.setenv("WHATSAPP_THIRD_PARTY_MSGS_PER_DAY", "1")
    assert "Daily limit" in call(ctx("x", "t5"), contact="nova", text="again")


def test_audit_row_has_no_text_and_no_full_number(env):
    d = draft_id(call(ctx("x", "t1"), contact="nova", text="SECRET-BODY-123"))
    call(ctx("yes", "t2"), confirm_id=d)
    c = wa_outbound._db()
    try:
        rows = [dict(r) for r in c.execute("SELECT * FROM wa_sends")]
        dump = repr(rows) + repr([tuple(r) for r in c.execute("SELECT * FROM wa_recipients")])
    finally:
        c.close()
    assert len(rows) == 1 and rows[0]["result"] == "sent" and rows[0]["contact_id"] == "1" and rows[0]["new_recipient"] == 1
    assert "SECRET-BODY-123" not in dump and NOVA not in dump and NOVA[1:] not in dump


def test_pause_between_sends(env, monkeypatch):
    slept = []

    async def fake_sleep(s):
        slept.append(s)
    monkeypatch.setattr(wa_outbound, "asyncio", SimpleNamespace(sleep=fake_sleep, Lock=asyncio.Lock))   # not the global asyncio: background tasks sleep too
    monkeypatch.setenv("WHATSAPP_THIRD_PARTY_GAP_S", "5")
    monkeypatch.setattr(wa_outbound, "_last_send", 0.0)
    for i, who in enumerate(("nova", "luna")):
        d = draft_id(call(ctx("x", f"a{i}"), contact=who, text="hi"))
        call(ctx("yes", f"b{i}"), confirm_id=d)
    assert len(slept) == 1 and 0 < slept[0] <= 5


def test_text_limits_and_missing_pieces(env):
    assert "required" in call(ctx("x"), contact="nova", text=" ")
    assert "too long" in call(ctx("x"), contact="nova", text="a" * 1001)
    assert "Who is it for" in call(ctx("x"), text="hi")


def test_bridge_down_refuses(env):
    wa.CHANNEL.bridge_state["state"] = "logged_out"
    assert "not connected" in call(ctx("x"), contact="nova", text="hi")


def test_e164_and_mask():
    assert wa_outbound.to_e164("+44 7700 900123") == NOVA
    assert wa_outbound.to_e164("12") is None and wa_outbound.to_e164("abc") is None
    assert wa_outbound.mask(NOVA) == "+44 ••• ••• 123"


def test_tool_is_registered_and_logged_as_a_message_tool():
    from assist import toollog, undo_log
    from assist.tools import REGISTRY
    assert NAME in REGISTRY and REGISTRY[NAME].idempotency == "key"
    assert NAME in undo_log.REVERSIBILITY
    line = toollog.summarize_args(NAME, {"contact": "nova", "text": "secret words"})
    assert "to=nova" in line and "secret" not in line


NAME = T.NAME


def test_bridge_client_third_party_calls(monkeypatch):
    import httpx
    seen = []

    def handler(req):
        seen.append((req.url.path, req.headers.get("authorization")))
        body = req.read().decode()
        if req.url.path == "/lookup-number":
            return httpx.Response(200, json={"on_whatsapp": "447700900123" in body})
        if "447700900999" in body:
            return httpx.Response(404, json={"error": {"code": "wa.not_on_whatsapp"}})
        if "447700900500" in body:
            return httpx.Response(503, json={"error": {"code": "wa.not_connected"}})
        return httpx.Response(200, json={"id": "M1"})
    cli = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(wa.http, "client", lambda: cli)
    b = wa.Bridge("http://bridge", "tok")
    assert run(b.lookup_number(NOVA)) is True and run(b.lookup_number(LUNA)) is False
    assert run(b.send_to_number(NOVA, "hi")) == "M1" and seen[-1] == ("/send-to-number", "Bearer tok")
    with pytest.raises(wa.NotOnWhatsApp):
        run(b.send_to_number("+447700900999", "hi"))
    with pytest.raises(wa.BridgeError):
        run(b.send_to_number("+447700900500", "hi"))
