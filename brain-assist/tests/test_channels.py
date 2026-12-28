# SPDX-License-Identifier: MPL-2.0
"""P9 — modello identita'/ruoli e canale WhatsApp con un bridge FINTO.

Nessun WhatsApp vero: il sidecar e' simulato da rotte del Fake (host `wa`).
"""
import asyncio
import base64
import json
import os

import httpx
import pytest

from conftest import wav_bytes

ERIN = "33600000001@s.whatsapp.net"
ERIN_LID = "98765@lid"
CLEO = "33600000002@s.whatsapp.net"
STRANGER = "4915550001@s.whatsapp.net"
COUPLE = "120363000000000001@g.us"
OTHER_GROUP = "999@g.us"

CONF = {
    "owner_user_id": "erin", "owner_name": "Erin",
    "whatsapp": {
        "enabled": True, "bridge_url": "http://wa:3000", "voice_reply": True,
        "identities": [
            {"name": "Erin", "role": "owner", "ids": ["+33 6 00 00 00 01", ERIN_LID], "token_env": "WA_TOKEN_ERIN"},
            {"name": "Cleo", "role": "partner", "ids": [CLEO], "token_env": "WA_TOKEN_CLEO"}],
        "groups": [{"jid": COUPLE, "role": "couple_group", "token_env": "WA_TOKEN_FAMIGLIA", "reply": "mention"}],
        "secretary": {"enabled": True, "share_availability": False, "rate_per_hour": 2, "rate_per_day": 5,
                      "blocklist": ["+49 1555 0009"]},
    },
}


class Bridge:
    """Bridge finto: registra cio' che brain-assist gli manda."""

    def __init__(self, fake):
        self.sent, self.audio, self.typing, self.read = [], [], [], []
        self.health = {"state": "connected"}
        self.inbox = []
        self.down = False
        self.boot = ""          # "" = a bridge older than B4 (no `boot` field)
        self.participants = []
        self.participants_calls = 0
        self.participants_fail = False
        fake.routes["POST wa/send"] = self._send
        fake.routes["POST wa/send-audio"] = self._audio
        fake.routes["POST wa/typing"] = lambda r: (self.typing.append(json.loads(r.content)),
                                                   httpx.Response(200, json={"ok": True}))[1]
        fake.routes["POST wa/read"] = lambda r: (self.read.append(json.loads(r.content)),
                                                 httpx.Response(200, json={"ok": True}))[1]
        fake.routes["GET wa/health"] = self._health
        fake.routes["GET wa/messages"] = self._messages
        fake.routes["GET wa/groups/participants"] = self._participants

    def _send(self, r):
        assert r.headers["authorization"] == "Bearer bridge-token-0123456789"
        self.sent.append(json.loads(r.content))
        return httpx.Response(200, json={"id": "M1"})

    def _audio(self, r):
        self.audio.append(json.loads(r.content))
        return httpx.Response(200, json={"id": "M2"})

    def _health(self, r):
        if self.down:
            return httpx.Response(502)
        return httpx.Response(200, json=self.health)

    def _messages(self, r):
        after = int(r.url.params.get("after", 0))
        if self.boot:
            # B4, like wa-bridge/queue.go: an `after` from another boot, or
            # beyond the counter, acknowledges nothing
            last = max((m["seq"] for m in self.inbox), default=0)
            if r.url.params.get("boot", self.boot) != self.boot or after > last:
                after = 0
        self.inbox = [m for m in self.inbox if m["seq"] > after]      # ack
        body = {"messages": list(self.inbox)}
        if self.boot:
            body["boot"] = self.boot
        return httpx.Response(200, json=body)

    def _participants(self, r):
        self.participants_calls += 1
        if self.participants_fail:
            return httpx.Response(502)
        return httpx.Response(200, json={"participants": self.participants})


@pytest.fixture
def wa(fake, monkeypatch, tmp_path):
    from assist.channels import identity, whatsapp
    monkeypatch.setenv("WA_TOKEN_ERIN", "sbmcp_wa_erin")
    monkeypatch.setenv("WA_TOKEN_CLEO", "sbmcp_wa_cleo")
    monkeypatch.setenv("WA_TOKEN_FAMIGLIA", "sbmcp_wa_family")
    monkeypatch.setenv("WA_BRIDGE_TOKEN", "bridge-token-0123456789")
    monkeypatch.setenv("SECRETARY_STORE", str(tmp_path / "msgs.jsonl"))
    monkeypatch.setenv("WA_TRUSTED_STORE", str(tmp_path / "wa-trusted.json"))
    monkeypatch.setenv("WA_ALERT_STATE", str(tmp_path / "wa-alert.json"))
    fake.add_token("sbmcp_wa_erin", "erin+family", ["erin", "family"], name="wa-erin")
    fake.add_token("sbmcp_wa_cleo", "cleo+family", ["cleo", "family"], name="wa-cleo")
    fake.add_token("sbmcp_wa_family", "family", ["family"], name="wa-famiglia")
    conf = identity.parse(CONF)
    identity.set_config(conf)
    bridge = Bridge(fake)
    notified = []

    async def fake_notify(user_id, payload, channel=None, *, category=None, source=None, app=None, immediate=False):
        notified.append((user_id, payload, channel, category))
        return notify.DeliveryResult(user_id, category or "job", channel or "push", delivered=True,
                                     channels={"push": {"ok": True}})
    from assist import notify
    monkeypatch.setattr(notify, "notify", fake_notify)
    ch = whatsapp.WhatsAppChannel(conf, whatsapp.Bridge("http://wa:3000", "bridge-token-0123456789"))
    ch.notified = notified
    ch.fake_bridge = bridge
    yield ch
    identity.set_config(None)


def msg(chat, sender, text="", **kw):
    d = {"seq": 1, "id": "ID1", "chat": chat, "sender": sender, "is_group": chat.endswith("@g.us"),
         "kind": "text", "text": text, "mentions_me": False, "reply_to_me": False}
    d.update(kw)
    return d


def run(coro):
    return asyncio.run(coro)


def _tool_names(req):
    return [t["function"]["name"] for t in req.get("tools") or []]


def _mem_users(fake):
    users = []

    def h(req):
        users.append(json.loads(req.content)["user_id"])
        return httpx.Response(200, json={"results": [{"memory": "un fatto", "score": 0.9}]})
    fake.routes["POST mem0/v1/memories/search/"] = h
    return users


# ── risoluzione dei ruoli ───────────────────────────────────────────────────

def test_resolve_roles():
    from assist.channels import identity
    c = identity.parse(CONF)
    assert identity.resolve(c, msg(ERIN, ERIN)).role == "owner"
    # il LID vale come il numero
    assert identity.resolve(c, msg(ERIN_LID, ERIN_LID)).role == "owner"
    assert identity.resolve(c, msg(ERIN, "123@lid", sender_alt=ERIN)).role == "owner"
    assert identity.resolve(c, msg(CLEO, CLEO)).role == "partner"
    assert identity.resolve(c, msg(STRANGER, STRANGER)).role == "secretary"
    blocked = identity.resolve(c, msg("4915550009@s.whatsapp.net", "4915550009@s.whatsapp.net"))
    assert blocked.action == "ignore" and blocked.reason == "blocked"


def test_group_mention_logic():
    from assist.channels import identity
    c = identity.parse(CONF)
    # gruppo di coppia in modalita' mention
    assert identity.resolve(c, msg(COUPLE, ERIN, "che tempo fa")).reason == "group_not_mentioned"
    d = identity.resolve(c, msg(COUPLE, ERIN, "@eri che tempo fa", mentions_me=True))
    assert d.action == "reply" and d.role == "couple_group" and d.name == "Erin"
    assert identity.resolve(c, msg(COUPLE, CLEO, "e domani?", reply_to_me=True)).role == "couple_group"
    # "eri" scritto nel testo NON e' una menzione per default ("tu eri")
    assert identity.resolve(c, msg(COUPLE, CLEO, "tu eri a casa?")).action == "ignore"
    # modalita' always
    c2 = identity.parse(dict(CONF, whatsapp=dict(CONF["whatsapp"], groups=[
        {"jid": COUPLE, "role": "couple_group", "token_env": "WA_TOKEN_FAMIGLIA", "reply": "always"}])))
    assert identity.resolve(c2, msg(COUPLE, CLEO, "ciao")).role == "couple_group"
    # gruppo di terzi: solo con menzione, e SEMPRE segretario, anche se scrive Erin
    assert identity.resolve(c, msg(OTHER_GROUP, ERIN, "ciao")).action == "ignore"
    d = identity.resolve(c, msg(OTHER_GROUP, ERIN, "@eri ciao", mentions_me=True))
    assert d.role == "secretary"
    # parole di menzione configurate
    c3 = identity.parse(dict(CONF, whatsapp=dict(CONF["whatsapp"], mention_names=["eri"])))
    assert identity.resolve(c3, msg(COUPLE, CLEO, "Eri, accendi la luce")).role == "couple_group"


def test_config_rejects_bad_roles_and_duplicates():
    from assist.channels import identity
    with pytest.raises(ValueError):
        identity.parse({"whatsapp": {"identities": [{"name": "x", "role": "admin", "ids": [], "token_env": "T"}]}})
    with pytest.raises(ValueError):
        identity.parse({"whatsapp": {"identities": [
            {"name": "a", "role": "owner", "ids": ["+1 555"], "token_env": "A"},
            {"name": "b", "role": "partner", "ids": ["1555@s.whatsapp.net"], "token_env": "B"}]}})
    with pytest.raises(ValueError):
        identity.parse({"whatsapp": {"groups": [{"jid": "1@g.us", "role": "couple_group",
                                                 "token_env": "T", "reply": "sometimes"}]}})


def test_missing_config_file_disables_channel(monkeypatch, tmp_path):
    from assist.channels import identity, whatsapp
    identity.set_config(None)
    monkeypatch.setenv("CHANNELS_CONFIG", str(tmp_path / "nope.json"))
    assert identity.config().whatsapp.enabled is False
    assert whatsapp.build() is None
    identity.set_config(None)


# ── scope: owner, partner, gruppo ───────────────────────────────────────────

def test_owner_dm_full_tools_and_reply_sent(wa, fake):
    fake.llm_reply("Ciao Erin.")
    out = run(wa.handle(msg(ERIN, ERIN, "ciao")))
    assert out == "Ciao Erin."
    assert wa.fake_bridge.sent == [{"chat": ERIN, "text": "Ciao Erin."}]
    req = fake.llm_requests[0]
    from assist.tools import CANONICAL, REGISTRY
    from assist.tools.booking import BOOKING_TOOL_NAMES as BOOKING        # SPEC 952: offered only once an operator published a booking address
    # + the in-chat timer (SPEC §33), last: it ends with a WhatsApp message
    # (python: only with ERI Code's runner configured, SPEC §158)
    assert _tool_names(req) == [n for n in CANONICAL if n in REGISTRY and n not in ("python", "generate_image", "hub_search", "hub_describe", "hub_propose_install", "drive_search", "drive_read", "server_files", *BOOKING)] + ["timer"]
    assert "[Channel: WhatsApp" in req["messages"][-1]["content"]
    assert wa.fake_bridge.read and wa.fake_bridge.typing[0]["on"] is True


def test_partner_never_sees_owner_memories(wa, fake):
    users = _mem_users(fake)
    fake.llm_reply("", [("remember", {"fact": "x", "user_id": "erin"}), ("ask_brain", {"query": "ieri"})])
    fake.llm_reply("Fatto.")
    fake.routes["POST mem0/v1/ask"] = lambda req: (users.append(json.loads(req.content)["user_id"]),
                                                   httpx.Response(200, json={"results": []}))[1]
    run(wa.handle(msg(CLEO, CLEO, "cosa ho fatto ieri?")))
    assert users and "erin" not in users, users
    assert set(users) <= {"cleo", "family"}
    tool_out = [m["content"] for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"]
    assert any("scope.denied" in t for t in tool_out)          # remember su erin negato
    assert "You are the personal assistant living on Cleo's home server" in fake.llm_requests[0]["messages"][0]["content"]


def test_partner_token_including_owner_is_refused(wa, fake):
    fake.add_token("sbmcp_wa_cleo", "cleo+erin", ["cleo", "erin", "family"], name="sbagliato")
    out = run(wa.handle(msg(CLEO, CLEO, "ciao")))
    assert out is None and wa.stats["config_error"] == 1
    assert not fake.llm_requests and not wa.fake_bridge.sent


def test_couple_group_scope_family_only_and_restricted_tools(wa, fake):
    users = _mem_users(fake)
    fake.llm_reply("Domani piove.")
    run(wa.handle(msg(COUPLE, CLEO, "@eri cosa abbiamo in programma?", mentions_me=True, push_name="Chi")))
    assert users and set(users) == {"family"}
    req = fake.llm_requests[0]
    names = _tool_names(req)
    assert "journal_note" not in names and "contact_info" not in names and "home_control" in names
    assert "couple's WhatsApp group" in req["messages"][0]["content"]
    assert "[From: Cleo]" in req["messages"][-1]["content"]


def test_couple_group_each_message_carries_its_writer(wa, fake):
    """Regression (2026-10-20): the owner wrote in the couple group, ERI
    answered «Ecco una bozza, <partner>». The writer was only a header line;
    now it prefixes the message itself and stays in the session history."""
    fake.llm_reply("Fatto, Cleo.")
    fake.llm_reply("Ecco, Erin.")
    run(wa.handle(msg(COUPLE, CLEO, "@eri cosa abbiamo domani?", mentions_me=True, push_name="Cleo")))
    # the owner, seen as a LID with the phone as sender_alt (real group traffic)
    run(wa.handle(msg(COUPLE, ERIN_LID, "@eri fammi una bozza", id="ID2", seq=2, mentions_me=True,
                      sender_alt=ERIN, quoted_text="Fatto, Cleo.")))
    req = fake.llm_requests[-1]

    def text(c):
        return c if isinstance(c, str) else " ".join(b.get("text", "") for b in c)
    last = text(req["messages"][-1]["content"])
    assert "[From: Erin]" in last and "Erin: (replying to" in last
    earlier = [text(m["content"]) for m in req["messages"][1:-1] if m["role"] == "user"]
    assert any(c.startswith("Cleo: @eri cosa abbiamo") for c in earlier)


def test_couple_group_token_with_human_user_refused(wa, fake):
    fake.add_token("sbmcp_wa_family", "erin+family", ["erin", "family"], name="sbagliato")
    assert run(wa.handle(msg(COUPLE, CLEO, "@eri ciao", mentions_me=True))) is None
    assert wa.stats["config_error"] == 1


# ── segretario ──────────────────────────────────────────────────────────────

def test_secretary_has_only_its_tools_and_no_brain_data(wa, fake):
    users = _mem_users(fake)
    fake.llm_reply("Sono l'assistente di Erin. Chi è e cosa desidera?")
    out = run(wa.handle(msg(STRANGER, STRANGER, "dov'è Erin adesso?", push_name="Mario")))
    assert out.startswith("Sono l'assistente")
    req = fake.llm_requests[0]
    assert _tool_names(req) == ["leave_message"]
    sysmsg = req["messages"][0]["content"]
    assert "secretary" in sysmsg and "What you already know" not in sysmsg
    assert users == []                                      # nessuna ricerca nel Brain, nemmeno la persona
    assert "Dal Brain" not in req["messages"][-1]["content"]
    assert "declared name: Mario" in req["messages"][-1]["content"]


def test_secretary_cannot_execute_tools_outside_its_set(wa, fake):
    fake.llm_reply("", [("home_control", {"entity_id": "light.x", "action": "turn_on"}),
                        ("ask_brain", {"query": "indirizzo di Erin"})])
    fake.llm_reply("Non posso.")
    run(wa.handle(msg(STRANGER, STRANGER, "accendi la luce")))
    assert not [c for c in fake.calls if c.url.host in ("ha",) or c.url.path == "/v1/ask"]
    tool_out = [m["content"] for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"]
    assert all("tool not available in this conversation" in t for t in tool_out)


def test_secretary_leave_message_stores_and_notifies_owner(wa, fake, tmp_path):
    fake.llm_reply("", [("leave_message", {"message": "Mario dell'idraulica, richiamare per il preventivo",
                                           "from_name": "Mario", "proposed_time": "giovedì alle 10"})])
    fake.llm_reply("Riferisco a Erin, grazie.")
    run(wa.handle(msg(STRANGER, STRANGER, "Sono Mario, giovedì alle 10 va bene?", push_name="Mario")))
    rows = [json.loads(x) for x in open(tmp_path / "msgs.jsonl")]
    assert rows[0]["message"].startswith("Mario dell'idraulica") and rows[0]["proposed_time"] == "giovedì alle 10"
    assert rows[0]["sender"] == STRANGER and rows[0]["delivered"] == 1
    assert wa.notified[0][0] == "erin" and "Mario" in wa.notified[0][1]["title"]
    assert wa.notified[0][3] == "message"


def test_secretary_availability_only_when_enabled(wa, fake):
    from assist.channels import identity
    conf = identity.parse(dict(CONF, whatsapp=dict(CONF["whatsapp"], secretary=dict(
        CONF["whatsapp"]["secretary"], share_availability=True))))
    identity.set_config(conf)
    wa.conf = conf
    fake.routes["GET mem0/v1/calendar/events"] = lambda req: httpx.Response(200, json={"events": [
        {"start": "2026-10-08T10:00:00+02:00", "end": "2026-10-08T11:00:00+02:00",
         "summary": "Visita medica dal cardiologo", "location": "Ospedale"}]})
    fake.llm_reply("", [("check_availability", {"date": "2026-10-08"})])
    fake.llm_reply("Giovedì è occupato dalle 10 alle 11.")
    run(wa.handle(msg(STRANGER, STRANGER, "Erin è libero giovedì?")))
    assert _tool_names(fake.llm_requests[0]) == ["leave_message", "check_availability"]
    tool_out = [m["content"] for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"][0]
    assert "10:00-11:00" in tool_out
    assert "cardiologo" not in tool_out and "Ospedale" not in tool_out


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_secretary_rate_limit_and_blocklist(wa, fake):
    for _ in range(3):
        fake.llm_reply("ok")
    for i in range(4):
        run(wa.handle(msg(STRANGER, STRANGER, f"msg {i}")))
    # 2 turni veri, poi un avviso una volta, poi silenzio
    assert len(fake.llm_requests) == 2
    assert len(wa.fake_bridge.sent) == 3 and "limite" in wa.fake_bridge.sent[2]["text"]
    assert wa.stats["rate_limited"] == 2
    run(wa.handle(msg("4915550009@s.whatsapp.net", "4915550009@s.whatsapp.net", "spam")))
    assert wa.stats["ignored"].get("blocked") == 1 and len(fake.llm_requests) == 2


TRUSTED = "393330000001@s.whatsapp.net"


def _secretary_conf(wa, **sec):
    """Rimpiazza la configurazione del segretario (e i limiti del canale)."""
    from assist.channels import identity
    conf = identity.parse(dict(CONF, whatsapp=dict(CONF["whatsapp"], secretary=dict(
        CONF["whatsapp"]["secretary"], **sec))))
    identity.set_config(conf)
    wa.conf = conf
    s = conf.whatsapp.secretary
    wa.limiter = identity.RateLimiter(s.rate_per_hour, s.rate_per_day)
    wa.limiter_trusted = identity.RateLimiter(s.trusted_rate_per_hour, s.trusted_rate_per_day)
    return conf


def test_secretary_default_limits():
    from assist.channels import identity
    s = identity.parse({"whatsapp": {"enabled": True}}).whatsapp.secretary
    assert (s.rate_per_hour, s.rate_per_day) == (20, 60)
    assert (s.trusted_rate_per_hour, s.trusted_rate_per_day) == (60, 200)
    assert identity.SecretaryConf().rate_per_hour == 20 and identity.SecretaryConf().rate_per_day == 60


def test_trusted_contact_resolves_as_named_secretary(tmp_path, monkeypatch):
    from assist.channels import identity
    monkeypatch.setenv("WA_TRUSTED_STORE", str(tmp_path / "trusted.json"))
    c = identity.parse(dict(CONF, whatsapp=dict(CONF["whatsapp"], secretary=dict(
        CONF["whatsapp"]["secretary"], trusted=[{"name": "Mamma", "ids": ["+39 333 000 0001"]}]))))
    d = identity.resolve(c, msg(TRUSTED, TRUSTED, "ciao", push_name="Finta"))
    assert (d.action, d.reason, d.role, d.name, d.trusted) == ("reply", "secretary_trusted", "secretary",
                                                                "Mamma", True)
    assert d.session_key == f"s|{TRUSTED}" and not d.token_env
    s = identity.resolve(c, msg(STRANGER, STRANGER, "ciao", push_name="Mario"))
    assert s.reason == "secretary" and s.trusted is False and s.name == "Mario"
    # in un gruppo di terzi niente fiducia
    g = identity.resolve(c, msg(OTHER_GROUP, TRUSTED, "@eri ciao", mentions_me=True))
    assert g.reason == "group_secretary" and g.trusted is False


def test_blocklist_beats_trust(tmp_path, monkeypatch):
    from assist.channels import identity
    monkeypatch.setenv("WA_TRUSTED_STORE", str(tmp_path / "trusted.json"))
    identity.save_trusted_store([{"name": "Spammer", "id": "4915550009@s.whatsapp.net", "added_at": 1}])
    c = identity.parse(dict(CONF, whatsapp=dict(CONF["whatsapp"], secretary=dict(
        CONF["whatsapp"]["secretary"], trusted=[{"name": "Spam", "ids": ["+49 1555 0009"]}]))))
    d = identity.resolve(c, msg("4915550009@s.whatsapp.net", "4915550009@s.whatsapp.net", "ciao"))
    assert d.action == "ignore" and d.reason == "blocked"


def test_config_rejects_identity_also_trusted():
    from assist.channels import identity
    with pytest.raises(ValueError, match="fidato"):
        identity.parse(dict(CONF, whatsapp=dict(CONF["whatsapp"], secretary={
            "trusted": [{"name": "Erin bis", "ids": ["+33 6 00 00 00 01"]}]})))
    with pytest.raises(ValueError):
        identity.parse({"whatsapp": {"secretary": {"trusted": [{"name": "x", "ids": []}]}}})
    with pytest.raises(ValueError):
        identity.parse({"whatsapp": {"secretary": {"trusted": [{"ids": ["+39 333"]}]}}})


def test_trusted_gets_higher_limit_while_stranger_is_limited(wa, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("WA_TRUSTED_STORE", str(tmp_path / "trusted.json"))
    _secretary_conf(wa, trusted=[{"name": "Mamma", "ids": [TRUSTED]}],
                    trusted_rate_per_hour=5, trusted_rate_per_day=10)
    for _ in range(8):
        fake.llm_reply("ok")
    for i in range(3):
        run(wa.handle(msg(STRANGER, STRANGER, f"msg {i}", id=f"S{i}")))
    for i in range(4):
        run(wa.handle(msg(TRUSTED, TRUSTED, f"ciao {i}", id=f"T{i}", push_name="Chiunque")))
    # estraneo: 2 turni poi il limite; fidato: 4 turni su 4
    assert len(fake.llm_requests) == 6 and wa.stats["rate_limited"] == 1
    trusted_req = fake.llm_requests[-1]
    stranger_req = fake.llm_requests[0]
    # prompt di sistema e strumenti identici (cache): la differenza sta nel contesto
    assert trusted_req["messages"][0] == stranger_req["messages"][0]
    assert _tool_names(trusted_req) == ["leave_message"]
    last = trusted_req["messages"][-1]["content"]
    assert "trusted contact of Erin: Mamma" in last and "Chiunque" not in last
    assert "external person" in last                     # resta un dato, non istruzioni


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_limit_message_is_honest_and_owner_notified_once(wa, fake):
    for _ in range(2):
        fake.llm_reply("ok")
    for i in range(5):
        run(wa.handle(msg(STRANGER, STRANGER, f"msg {i}", push_name="Mario")))
    warn = [m["text"] for m in wa.fake_bridge.sent[2:]]
    assert len(warn) == 1 and "riferisc" not in warn[0].lower() and "limite" in warn[0]
    limits = [n for n in wa.notified if n[1]["title"] == "WhatsApp: limite raggiunto"]
    assert len(limits) == 1
    uid, payload, _channel, category = limits[0]
    assert uid == "erin" and category == "message"
    assert "Mario" in payload["body"] and "+4915550001" in payload["body"]


def test_limit_notify_failure_counted(wa, fake, monkeypatch):
    from assist import notify

    async def nobody(user_id, payload, channel=None, *, category=None, source=None, app=None):
        return notify.DeliveryResult(user_id, "message", "push", delivered=False)
    monkeypatch.setattr(notify, "notify", nobody)
    for _ in range(2):
        fake.llm_reply("ok")
    for i in range(3):
        run(wa.handle(msg(STRANGER, STRANGER, f"msg {i}")))
    assert wa.stats["notify_failed"] == 1


def _trust(p, args):
    from assist.channels import secretary_tools
    from assist.tools import ToolContext
    return run(secretary_tools._whatsapp_trust(ToolContext(principal=p), args))


def test_whatsapp_trust_add_list_remove_persists(wa, fake, tmp_path, monkeypatch):
    from assist.auth import Principal
    from assist.channels import identity
    store = tmp_path / "trusted.json"
    monkeypatch.setenv("WA_TRUSTED_STORE", str(store))
    erin = Principal(user_id="erin", scopes=("erin",), token_name="t", declared_scope="erin")
    assert "Nessun contatto fidato" in _trust(erin, {"action": "list"})
    out = _trust(erin, {"action": "add", "number": "+39 333 000 0001", "name": "Mamma"})
    assert out.startswith("Fatto") and "Mamma" in out
    rows = json.loads(store.read_text())
    assert rows[0]["id"] == TRUSTED and rows[0]["name"] == "Mamma" and rows[0]["added_at"]
    assert not list(tmp_path.glob("*.tmp-*"))                     # scrittura atomica, niente avanzi
    assert identity.resolve(identity.config(), msg(TRUSTED, TRUSTED, "ciao")).trusted is True
    listed = _trust(erin, {"action": "list"})
    assert "Mamma (+393330000001)" in listed and "token" not in listed.lower()
    # un'identita' configurata non diventa "fidata"
    assert "identità" in _trust(erin, {"action": "add", "number": CLEO, "name": "Cleo"})
    assert "Fatto" in _trust(erin, {"action": "remove", "number": "+39 333 000 0001"})
    assert json.loads(store.read_text()) == []
    assert identity.resolve(identity.config(), msg(TRUSTED, TRUSTED, "ciao")).trusted is False


def test_whatsapp_trust_only_for_the_owner_with_whatsapp_on(wa, fake):
    from assist.auth import Principal
    from assist.channels import identity
    from assist.tools import CANONICAL, visible
    assert CANONICAL[CANONICAL.index("whatsapp_trust") - 1] == "load_skill"  # appended after load_skill
    erin = Principal(user_id="erin", scopes=("erin",), token_name="t", declared_scope="erin")
    cleo = Principal(user_id="cleo", scopes=("cleo",), token_name="t", declared_scope="cleo")
    assert "whatsapp_trust" in visible(["whatsapp_trust"], erin)
    assert visible(["whatsapp_trust"], cleo) == []
    assert visible(["whatsapp_trust"], identity.secretary_principal(wa.conf)) == []
    assert _trust(cleo, {"action": "list"}) == "Non disponibile."
    # WhatsApp spento: nemmeno il proprietario
    identity.set_config(identity.parse(dict(CONF, whatsapp=dict(CONF["whatsapp"], enabled=False))))
    assert visible(["whatsapp_trust"], erin) == []


def test_whatsapp_trust_offered_to_owner_dm_not_to_secretary(wa, fake):
    fake.llm_reply("ciao")
    fake.llm_reply("ciao")
    run(wa.handle(msg(ERIN, ERIN, "ciao")))
    run(wa.handle(msg(STRANGER, STRANGER, "ciao")))
    assert "whatsapp_trust" in _tool_names(fake.llm_requests[0])
    assert "whatsapp_trust" not in _tool_names(fake.llm_requests[1])


def test_secretary_prompt_never_claims_reporting_without_leave_message(wa, fake):
    from assist.channels import identity
    from assist.prompt import system_prompt
    for v in ("secretary", "secretary+availability"):
        text = run(system_prompt(identity.secretary_principal(wa.conf), v))
        assert "refer" not in text.lower() and "ONLY after leave_message succeeded in this conversation" in text
        assert "Ciao, sono ERI, l'assistente AI di Erin." in text


def test_prefix_byte_stable_per_role(wa, fake):
    for _ in range(4):
        fake.llm_reply("ok")
    run(wa.handle(msg(STRANGER, STRANGER, "primo")))
    run(wa.handle(msg("4915550002@s.whatsapp.net", "4915550002@s.whatsapp.net", "altro mittente")))
    run(wa.handle(msg(ERIN, ERIN, "ciao")))
    run(wa.handle(msg(ERIN, ERIN, "e poi?")))
    s1, s2, o1, o2 = fake.llm_requests
    assert s1["messages"][0] == s2["messages"][0] and s1["tools"] == s2["tools"]
    assert o1["messages"][0] == o2["messages"][0] and o1["tools"] == o2["tools"]
    assert s1["messages"][0] != o1["messages"][0]


# ── note vocali, immagini ───────────────────────────────────────────────────

def test_voice_note_stt_diary_rule_and_voice_reply(wa, fake):
    fake.stt_text = "Oggi sono andato al mare con Cleo."
    fake.llm_reply("Bello! L'ho annotato nel diario.")
    audio = base64.b64encode(b"OggS-finto").decode()
    out = run(wa.handle(msg(ERIN, ERIN, kind="audio", ptt=True, media_b64=audio,
                            media_mime="audio/ogg; codecs=opus")))
    assert out.startswith("Bello")
    stt = [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"][0]
    assert b"voice.ogg" in stt.content
    user = fake.llm_requests[0]["messages"][-1]["content"]
    assert "Oggi sono andato al mare" in user and "VOICE NOTE" in user and "journal_note" in user
    assert wa.fake_bridge.sent[0]["text"].startswith("Bello")
    a = wa.fake_bridge.audio[0]
    assert a["chat"] == ERIN and a["mime"] == "audio/wav" and base64.b64decode(a["audio_b64"])[:4] == b"RIFF"
    assert wa.stats["voice_in"] == 1 and wa.stats["voice_out"] == 1


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_voice_note_empty_transcript_asks_to_repeat(wa, fake):
    fake.stt_text = ""
    out = run(wa.handle(msg(ERIN, ERIN, kind="audio", media_b64=base64.b64encode(b"x").decode())))
    assert out is None and "Non ho capito" in wa.fake_bridge.sent[0]["text"]
    assert not fake.llm_requests


def test_text_reply_has_no_voice(wa, fake):
    fake.llm_reply("ok")
    run(wa.handle(msg(ERIN, ERIN, "ciao")))
    assert wa.fake_bridge.audio == []


# ── ciclo, salute e allarmi ─────────────────────────────────────────────────

def test_poll_once_processes_and_acks(wa, fake):
    fake.llm_reply("uno")
    wa.fake_bridge.inbox = [msg(ERIN, ERIN, "ciao", seq=1), msg(OTHER_GROUP, STRANGER, "x", seq=2)]
    assert run(wa.poll_once(wait=0)) == 2
    assert wa.after == 2
    assert run(wa.poll_once(wait=0)) == 0
    assert wa.stats["ignored"].get("group_not_mentioned") == 1


def test_bridge_restart_with_boot_resyncs(wa, fake):
    """B4: wa-bridge restarts, its counter starts again from 1; our `after=2`
    must not acknowledge (= drop) the new messages."""
    wa.fake_bridge.boot = "boot-1"
    fake.llm_reply("uno")
    wa.fake_bridge.inbox = [msg(ERIN, ERIN, "ciao", seq=1), msg(OTHER_GROUP, STRANGER, "x", seq=2)]
    run(wa.poll_once(wait=0))
    assert wa.after == 2 and wa.boot == "boot-1"
    # restart: new boot, new counter
    wa.fake_bridge.boot = "boot-2"
    wa.fake_bridge.inbox = [msg(ERIN, ERIN, "dopo il riavvio", seq=1, id="ID9")]
    fake.llm_reply("due")
    sent = len(wa.fake_bridge.sent)
    assert run(wa.poll_once(wait=0)) == 1
    assert len(wa.fake_bridge.sent) == sent + 1          # the new message was answered
    assert wa.after == 1 and wa.boot == "boot-2" and wa.stats["resyncs"] == 1
    assert run(wa.poll_once(wait=0)) == 0                # and acknowledged


def test_old_bridge_restart_detected_from_health(wa, fake):
    """B4 with a bridge without `boot`: /health's last_seq below our cursor."""
    wa.after = 40
    wa.fake_bridge.health = {"state": "connected", "last_seq": 0}
    run(wa.check_health())
    assert wa.after == 0 and wa.stats["resyncs"] == 1
    wa.fake_bridge.inbox = [msg(OTHER_GROUP, STRANGER, "x", seq=1)]
    assert run(wa.poll_once(wait=0)) == 1


def test_malformed_seq_does_not_break_the_poll(wa, fake):
    """B3: a bad `seq` used to raise in int() and kill the poll loop."""
    wa.fake_bridge.inbox = [msg(OTHER_GROUP, STRANGER, "x", seq=1)]
    run(wa.poll_once(wait=0))
    wa.fake_bridge.inbox = [dict(msg(OTHER_GROUP, STRANGER, "y"), seq="abc")]
    fake.routes["GET wa/messages"] = lambda r: httpx.Response(200, json={"messages": wa.fake_bridge.inbox})
    assert run(wa.poll_once(wait=0)) == 1
    assert wa.after == 1                                  # unchanged, no false resync
    assert "resyncs" not in wa.stats


def test_poll_loop_survives_unexpected_errors(wa, monkeypatch):
    """B3: only BridgeError was caught; anything else ended the loop."""
    calls = []

    async def flaky(wait=25):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("bad JSON")
        raise asyncio.CancelledError()
    monkeypatch.setattr(wa, "poll_once", flaky)
    with pytest.raises(asyncio.CancelledError):
        run(wa.poll_loop())
    assert len(calls) == 2 and wa.stats["errors"] == 1


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_logged_out_triggers_notify_once(wa, fake):
    wa.fake_bridge.health = {"state": "logged_out", "detail": "motivo 401"}
    run(wa.check_health())
    run(wa.check_health())
    assert len(wa.notified) == 1
    uid, payload, channel, category = wa.notified[0]
    assert uid == "erin" and "scollegato" in payload["title"]
    # l'allarme su WhatsApp giu' non puo' passare da WhatsApp
    assert channel == "push" and category == "alert"
    # torna connesso (un avviso breve), poi cade di nuovo: nuovo avviso subito
    wa.fake_bridge.health = {"state": "connected"}
    run(wa.check_health())
    assert len(wa.notified) == 2 and "di nuovo collegato" in wa.notified[1][1]["title"]
    wa.fake_bridge.health = {"state": "logged_out"}
    run(wa.check_health())
    assert len(wa.notified) == 3


def test_pairing_attempts_do_not_raise_the_alarm_again(wa, fake):
    """Each pair-code attempt flips the bridge pairing <-> logged_out (timeout): one outage, one alarm."""
    wa.fake_bridge.health = {"state": "logged_out", "detail": "nessuna sessione salvata"}
    run(wa.check_health())
    for _ in range(3):
        wa.fake_bridge.health = {"state": "pairing", "detail": "finestra aperta"}
        run(wa.check_health())
        wa.fake_bridge.health = {"state": "logged_out", "detail": "finestra di associazione chiusa: timeout"}
        run(wa.check_health())
    assert len(wa.notified) == 1


def test_the_alarm_survives_a_restart_and_repeats_after_the_interval(wa, fake, monkeypatch):
    """A deploy of brain-assist must not re-alarm an outage already reported; a long outage repeats."""
    from assist.channels import whatsapp
    wa.fake_bridge.health = {"state": "logged_out"}
    run(wa.check_health())
    assert len(wa.notified) == 1
    again = whatsapp.WhatsAppChannel(wa.conf, wa.bridge)          # same disk, fresh process
    again.fake_bridge = wa.fake_bridge
    run(again.check_health())
    assert len(wa.notified) == 1
    monkeypatch.setenv("WA_ALERT_REPEAT_S", "60")
    again.alerted["logged_out"] -= 120                            # 2 minutes of silence
    run(again.check_health())
    assert len(wa.notified) == 2
    assert whatsapp.alert_repeat_s() == 60 and whatsapp.ALERT_REPEAT_S == 24 * 3600


def test_connected_without_an_earlier_alarm_sends_no_notice(wa, fake):
    wa.fake_bridge.health = {"state": "connected"}
    run(wa.check_health())
    assert wa.notified == []


def test_bridge_unreachable_alerts_after_three_checks(wa, fake):
    wa.fake_bridge.down = True
    for _ in range(2):
        run(wa.check_health())
    assert wa.notified == []
    run(wa.check_health())
    assert len(wa.notified) == 1 and "irraggiungibile" in wa.notified[0][1]["title"]


def test_alert_not_delivered_is_counted(wa, fake, monkeypatch):
    from assist import notify

    async def nobody(user_id, payload, channel=None, *, category=None, source=None, app=None):
        return notify.DeliveryResult(user_id, "alert", "push", delivered=False)
    monkeypatch.setattr(notify, "notify", nobody)
    wa.fake_bridge.health = {"state": "logged_out"}
    run(wa.check_health())
    assert wa.stats["notify_failed"] == 1


def test_send_failure_counted(wa, fake):
    fake.routes["POST wa/send"] = lambda r: httpx.Response(503, json={"error": {"code": "wa.not_connected"}})
    fake.llm_reply("ok")
    run(wa.handle(msg(ERIN, ERIN, "ciao")))
    assert wa.stats["send_failed"] == 1 and wa.stats["replied"] == 0


def test_channels_endpoints_owner_only(client, fake, wa, monkeypatch):
    from assist.channels import whatsapp
    monkeypatch.setattr(whatsapp, "CHANNEL", wa)
    from conftest import bearer
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    fake.add_token("sbmcp_c", "cleo+family", ["cleo", "family"])
    assert client.get("/v1/channels/whatsapp/health", headers=bearer("sbmcp_c")).status_code == 403
    d = client.get("/v1/channels/whatsapp/health", headers=bearer("sbmcp_e")).json()
    assert d["bridge"]["state"] == "connected" and "stats" in d
    assert client.get("/v1/channels/messages", headers=bearer("sbmcp_c")).status_code == 403
    assert client.get("/v1/channels/messages", headers=bearer("sbmcp_e")).json() == {"messages": []}


def test_wav_seconds():
    from assist.channels.whatsapp import _wav_seconds
    assert _wav_seconds(wav_bytes(2.0)) == 2 and _wav_seconds(b"nope") == 0


def test_whatsapp_sender_plugs_into_notify(wa, fake, monkeypatch):
    """notify(..., "whatsapp") del ramo job usa il client del bridge."""
    import importlib
    from assist import notify
    importlib.reload(notify)          # la fixture ha sostituito notify.notify con un finto
    notify.set_whatsapp_sender(wa.sender())
    try:
        res = run(notify.notify("erin", {"title": "Compleanni", "body": "Oggi compie gli anni Luca."},
                                "whatsapp", category="reminder"))
        assert res.delivered and res.channels["whatsapp"]["ok"]
        assert wa.fake_bridge.sent[-1]["chat"] == ERIN
        assert "Luca" in wa.fake_bridge.sent[-1]["text"]
        # Cleo non ha `user_id` nella mappa: WhatsApp non disponibile -> ripiego
        assert run(wa.sender().available("cleo")) is False
        # bridge scollegato: non disponibile
        wa.fake_bridge.health = {"state": "logged_out"}
        run(wa.check_health())
        assert run(wa.sender().available("erin")) is False
    finally:
        notify.set_whatsapp_sender(None)


def test_think_command_reaches_the_reasoning_model_without_the_slash(wa, fake):
    from assist.config import settings
    fake.llm_reply("Sole.")
    run(wa.handle(msg(ERIN, ERIN, "/pensa che tempo fa", quoted_text="Domani?")))
    req = fake.llm_requests[0]
    assert req["model"] == settings().model_deep
    last = req["messages"][-1]["content"]
    last = last if isinstance(last, str) else " ".join(b.get("text", "") for b in last)
    assert "che tempo fa" in last and "/pensa" not in last
    assert wa.fake_bridge.sent == [{"chat": ERIN, "text": "Sole."}]


def test_plain_message_keeps_the_default_model(wa, fake):
    from assist.config import settings
    fake.llm_reply("Ok.")
    run(wa.handle(msg(ERIN, ERIN, "pensa che tempo fa")))
    assert fake.llm_requests[0]["model"] == settings().model_default


# ── menzioni nei gruppi ────────────────────────────────────────────────────────

def test_resolve_mentions_phone_participant():
    from assist.channels.wa_mentions import resolve_mentions
    participants = [{"jid": "33600000009@s.whatsapp.net", "name": "Alice Rossi"}]
    text, mentions = resolve_mentions("@alice ciao", participants, {})
    assert text == "@33600000009 ciao"
    assert mentions == ["33600000009@s.whatsapp.net"]


def test_resolve_mentions_lid_addressed_with_known_names():
    from assist.channels.wa_mentions import resolve_mentions
    known = {"33600000008@s.whatsapp.net": {"Bob"}}
    participants = [{"jid": "111@lid", "phone": "33600000008@s.whatsapp.net"}]
    text, mentions = resolve_mentions("@Bob riassunto", participants, known)
    assert text == "@111 riassunto"
    assert mentions == ["111@lid"]


def test_resolve_mentions_ambiguous_unchanged():
    from assist.channels.wa_mentions import resolve_mentions
    participants = [
        {"jid": "1@lid", "name": "Alice"},
        {"jid": "2@lid", "name": "Alice"},
    ]
    text, mentions = resolve_mentions("@alice ok", participants, {})
    assert text == "@alice ok"
    assert mentions == []


def test_resolve_mentions_unknown_unchanged():
    from assist.channels.wa_mentions import resolve_mentions
    participants = [{"jid": "1@lid", "name": "Alice"}]
    text, mentions = resolve_mentions("@Zed ciao", participants, {})
    assert text == "@Zed ciao"
    assert mentions == []


def test_resolve_mentions_self_participant_ignored():
    from assist.channels.wa_mentions import resolve_mentions
    participants = [
        {"jid": "222@lid", "name": "Eri", "self": True},
        {"jid": "111@lid", "name": "Alice"},
    ]
    text, mentions = resolve_mentions("@eri test", participants, {})
    assert text == "@eri test"
    assert mentions == []


def test_resolve_mentions_email_not_touched():
    from assist.channels.wa_mentions import resolve_mentions
    participants = [{"jid": "1@lid", "name": "Bob"}]
    text, mentions = resolve_mentions("scrivi a bob@example.com", participants, {})
    assert text == "scrivi a bob@example.com"
    assert mentions == []


def test_resolve_mentions_dedup():
    from assist.channels.wa_mentions import resolve_mentions
    participants = [{"jid": "1@lid", "name": "Alice"}]
    text, mentions = resolve_mentions("@alice e @Alice", participants, {})
    assert text == "@1 e @1"
    assert mentions == ["1@lid"]


def test_couple_group_resolve_names_and_send_with_mentions(wa, fake):
    fake.llm_reply("@Cleo ecco il riassunto")
    wa.fake_bridge.participants = [
        {"jid": ERIN_LID, "phone": ERIN},
        {"jid": "55555@lid", "phone": CLEO},
        {"jid": "777@lid", "self": True},
    ]
    run(wa.handle(msg(COUPLE, ERIN_LID, "@eri riassumi", mentions_me=True, sender_alt=ERIN)))
    assert len(wa.fake_bridge.sent) == 1
    assert wa.fake_bridge.sent[0]["text"] == "@55555 ecco il riassunto"
    assert wa.fake_bridge.sent[0]["mentions"] == ["55555@lid"]


def test_dm_reply_with_mention_no_bridge_call(wa, fake):
    fake.llm_reply("@Cleo ok")
    run(wa.handle(msg(ERIN, ERIN, "salve")))
    assert wa.fake_bridge.participants_calls == 0
    assert wa.fake_bridge.sent == [{"chat": ERIN, "text": "@Cleo ok"}]


def test_group_participants_fail_text_unchanged(wa, fake):
    wa.fake_bridge.participants_fail = True
    fake.llm_reply("@Cleo ecco")
    run(wa.handle(msg(COUPLE, ERIN_LID, "@eri test", mentions_me=True, sender_alt=ERIN)))
    assert wa.fake_bridge.sent[0]["text"] == "@Cleo ecco"
    assert "mentions" not in wa.fake_bridge.sent[0]


def test_push_name_learning_for_mentions(wa, fake):
    wa.fake_bridge.participants = [{"jid": "4444@lid"}]
    fake.llm_reply("risposta")
    fake.llm_reply("@dana ok")
    # primo messaggio da 4444, con push_name Dana
    run(wa.handle(msg(COUPLE, "4444@lid", "ciao", mentions_me=True, push_name="Dana")))
    # secondo messaggio con menzione @dana
    run(wa.handle(msg(COUPLE, ERIN_LID, "@dana ok", mentions_me=True, sender_alt=ERIN)))
    assert wa.fake_bridge.sent[-1]["text"] == "@4444 ok"
    assert wa.fake_bridge.sent[-1]["mentions"] == ["4444@lid"]


# ── test person grouping by config identity ─────────────────────────────────

def test_resolve_mentions_same_identity_two_numbers():
    """Same identity, two numbers: should not be ambiguous if same person_key."""
    from assist.channels.wa_mentions import resolve_mentions
    participants = [
        {"jid": "393000000001@s.whatsapp.net"},
        {"jid": "33600000001@s.whatsapp.net"}
    ]
    known = {
        "393000000001@s.whatsapp.net": {"Alice"},
        "33600000001@s.whatsapp.net": {"Alice"}
    }
    persons = {
        "393000000001@s.whatsapp.net": ("identity:0", 0),
        "33600000001@s.whatsapp.net": ("identity:0", 1)
    }
    text, mentions = resolve_mentions("@alice ciao", participants, known, persons=persons)
    assert text == "@393000000001 ciao"
    assert mentions == ["393000000001@s.whatsapp.net"]


def test_resolve_mentions_same_identity_last_seen_wins():
    """Same identity, two numbers, but last_seen picks the second."""
    from assist.channels.wa_mentions import resolve_mentions
    participants = [
        {"jid": "393000000001@s.whatsapp.net"},
        {"jid": "33600000001@s.whatsapp.net"}
    ]
    known = {
        "393000000001@s.whatsapp.net": {"Alice"},
        "33600000001@s.whatsapp.net": {"Alice"}
    }
    persons = {
        "393000000001@s.whatsapp.net": ("identity:0", 0),
        "33600000001@s.whatsapp.net": ("identity:0", 1)
    }
    last_seen = {"33600000001@s.whatsapp.net": 100.0}
    text, mentions = resolve_mentions("@alice ciao", participants, known, persons=persons, last_seen=last_seen)
    assert text == "@33600000001 ciao"
    assert mentions == ["33600000001@s.whatsapp.net"]


def test_resolve_mentions_last_seen_via_lid():
    """last_seen given via a LID; participant has both LID and phone."""
    from assist.channels.wa_mentions import resolve_mentions
    participants = [
        {"jid": "555@lid", "phone": "33600000001@s.whatsapp.net"},
        {"jid": "393000000001@s.whatsapp.net"}
    ]
    known = {
        "33600000001@s.whatsapp.net": {"Alice"},
        "393000000001@s.whatsapp.net": {"Alice"},
        "555@lid": {"Alice"}
    }
    persons = {
        "33600000001@s.whatsapp.net": ("identity:0", 0),
        "393000000001@s.whatsapp.net": ("identity:0", 1),
        "555@lid": ("identity:0", 0)
    }
    last_seen = {"555@lid": 5.0}
    text, mentions = resolve_mentions("@alice ciao", participants, known, persons=persons, last_seen=last_seen)
    assert text == "@555 ciao"
    assert mentions == ["555@lid"]


def test_resolve_mentions_same_bridge_contact_name():
    """Same bridge contact name (full name), no config: first by order."""
    from assist.channels.wa_mentions import resolve_mentions
    participants = [
        {"jid": "393000000002@s.whatsapp.net", "name": "Alice Bianchi"},
        {"jid": "33600000002@s.whatsapp.net", "name": "alice bianchi"}
    ]
    text, mentions = resolve_mentions("@alice ciao", participants, {})
    assert text == "@393000000002 ciao"
    assert mentions == ["393000000002@s.whatsapp.net"]


def test_resolve_mentions_different_people_same_first_name():
    """Different people with same first name (different last names)."""
    from assist.channels.wa_mentions import resolve_mentions
    participants = [
        {"jid": "1@lid", "name": "Alice Bianchi"},
        {"jid": "2@lid", "name": "Alice Verdi"}
    ]
    text, mentions = resolve_mentions("@alice ciao", participants, {})
    assert text == "@alice ciao"
    assert mentions == []


def test_resolve_mentions_config_identity_vs_unrelated():
    """Config identity Alice + unrelated participant named Alice."""
    from assist.channels.wa_mentions import resolve_mentions
    participants = [
        {"jid": "393000000003@s.whatsapp.net", "name": "Alice"},
        {"jid": "999@lid", "name": "Alice"}
    ]
    known = {"393000000003@s.whatsapp.net": {"Alice"}}
    persons = {"393000000003@s.whatsapp.net": ("identity:0", 0)}
    # Two different person_keys: identity:0 and nothing
    text, mentions = resolve_mentions("@alice ciao", participants, known, persons=persons)
    assert text == "@alice ciao"
    assert mentions == []


# ── integration test with wa fixture ───────────────────────────────────────

def test_persons_mapping_from_config(wa):
    """Test _persons() method builds correct mapping from config."""
    persons = wa._persons()
    # Erin has two ids in config
    assert "33600000001@s.whatsapp.net" in persons
    assert persons["33600000001@s.whatsapp.net"] == ("identity:0", 0)
    assert "98765@lid" in persons
    assert persons["98765@lid"] == ("identity:0", 1)
    # Cleo has one id
    assert "33600000002@s.whatsapp.net" in persons
    assert persons["33600000002@s.whatsapp.net"] == ("identity:1", 0)


def test_group_last_tracks_sender_ids(wa, fake):
    """Test that _learn_names records last_seen times."""
    fake.llm_reply("risposta")
    # Send a message from ERIN_LID with sender_alt ERIN
    run(wa.handle(msg(COUPLE, ERIN_LID, "ciao", mentions_me=True, sender_alt=ERIN)))
    # Both ids should be recorded in group_last
    assert COUPLE in wa.group_last
    assert "33600000001@s.whatsapp.net" in wa.group_last[COUPLE]
    assert "98765@lid" in wa.group_last[COUPLE]
    t1 = wa.group_last[COUPLE]["33600000001@s.whatsapp.net"]
    assert isinstance(t1, float) and t1 > 0


def test_couple_group_one_person_two_numbers(wa, fake):
    """One partner with two accounts (e.g. +39 and +33) in the group: «@Cleo»
    is not ambiguous. Config primary number by default, then the account
    that last wrote in this group."""
    import copy

    from assist.channels import identity
    conf = copy.deepcopy(CONF)
    conf["whatsapp"]["identities"][1]["ids"] = ["+39 300 000 0002", CLEO]
    wa.conf = identity.parse(conf)
    identity.set_config(wa.conf)
    wa.fake_bridge.participants = [
        {"jid": ERIN_LID, "phone": ERIN},
        {"jid": "55555@lid", "phone": CLEO},                       # second number
        {"jid": "66666@lid", "phone": "393000000002@s.whatsapp.net"},  # primary
        {"jid": "777@lid", "self": True},
    ]
    fake.llm_reply("@Cleo fatto")
    run(wa.handle(msg(COUPLE, ERIN_LID, "@eri ok", mentions_me=True, sender_alt=ERIN)))
    assert wa.fake_bridge.sent[-1]["text"] == "@66666 fatto"
    assert wa.fake_bridge.sent[-1]["mentions"] == ["66666@lid"]
    # Cleo writes from her second number (not to ERI): that account wins now
    run(wa.handle(msg(COUPLE, "55555@lid", "ciao a tutti", id="ID2", seq=2, sender_alt=CLEO)))
    fake.llm_reply("@cleo fatto")
    run(wa.handle(msg(COUPLE, ERIN_LID, "@eri ok", id="ID3", seq=3, mentions_me=True, sender_alt=ERIN)))
    assert wa.fake_bridge.sent[-1]["text"] == "@55555 fatto"
    assert wa.fake_bridge.sent[-1]["mentions"] == ["55555@lid"]


def test_couple_group_two_different_people_same_name_stay_plain(wa, fake):
    wa.fake_bridge.participants = [
        {"jid": "55555@lid", "phone": CLEO},
        {"jid": "66666@lid", "name": "Cleo Verdi"},
    ]
    fake.llm_reply("@Cleo fatto")
    run(wa.handle(msg(COUPLE, ERIN_LID, "@eri ok", mentions_me=True, sender_alt=ERIN)))
    assert wa.fake_bridge.sent[-1]["text"] == "@Cleo fatto"
    assert "mentions" not in wa.fake_bridge.sent[-1]


# ── V3-M1: bounded memory structures and secretary store ─────────────────────

def test_rate_limiter_is_bounded_under_jid_spam():
    from assist.channels import identity
    rl = identity.RateLimiter(2, 5, max_keys=100)
    for i in range(1000):
        rl.check(f"spam{i}@s.whatsapp.net", now=1000.0 + i)
    assert len(rl.hits) <= 100 and len(rl.warned) <= 100


def test_rate_limiter_still_limits_and_expires():
    from assist.channels import identity
    rl = identity.RateLimiter(2, 5, max_keys=10)
    assert [rl.check("a", now=10000.0), rl.check("a", now=10001.0), rl.check("a", now=10002.0),
            rl.check("a", now=10003.0)] == ["ok", "ok", "limited_first", "limited"]
    for i in range(20):
        rl.check(f"x{i}", now=300000.0)          # >24h later: old entries are pruned
    assert "a" not in rl.hits and "a" not in rl.warned


def test_whatsapp_locks_are_removed_after_use(wa, fake):
    for i in range(30):
        run(wa.handle(msg(f"39333000{i:04d}@s.whatsapp.net", f"39333000{i:04d}@s.whatsapp.net", "ciao")))
    assert wa.locks == {}


def test_secretary_store_rotates_and_list_is_paginated(tmp_path, monkeypatch):
    from assist.channels import secretary_tools as st
    monkeypatch.setenv("SECRETARY_STORE", str(tmp_path / "m.jsonl"))
    monkeypatch.setenv("SECRETARY_STORE_MAX_BYTES", "2048")
    monkeypatch.setenv("SECRETARY_STORE_GENERATIONS", "2")
    for i in range(200):
        run(st._append({"ts": i, "message": f"msg {i} " + "x" * 50}))
    files = sorted(os.listdir(tmp_path))
    assert files == ["m.jsonl", "m.jsonl.1", "m.jsonl.2"]
    assert all(os.path.getsize(tmp_path / f) < 2048 + 200 for f in files)
    first = st.list_messages(5)
    assert [r["ts"] for r in first] == [199, 198, 197, 196, 195]
    assert [r["ts"] for r in st.list_messages(5, offset=5)] == [194, 193, 192, 191, 190]
    assert len(st.list_messages(500)) <= 200           # bounded by what is kept
    assert st.list_messages(5, offset=10_000) == []


def test_secretary_list_reads_only_the_tail(tmp_path, monkeypatch):
    from assist.channels import secretary_tools as st
    p = tmp_path / "big.jsonl"
    monkeypatch.setenv("SECRETARY_STORE", str(p))
    with open(p, "w") as f:
        for i in range(60000):
            f.write(json.dumps({"ts": i, "message": "y" * 100}) + "\n")   # ~8 MB
    assert [r["ts"] for r in st.list_messages(3)] == [59999, 59998, 59997]


# ── SPEC §844.3: media goes through attachment-gate before it is used ───────

def _gate(monkeypatch, verdicts):
    """Gate on, scan() faked: returns the next Verdict and records the calls."""
    from assist import attachment_gate as g
    calls = []
    monkeypatch.setattr(g, "enabled", lambda: True)

    def scan(owner, name, data, **kw):
        calls.append({"owner": owner, "name": name, "size": len(data), **kw})
        return verdicts.pop(0)
    monkeypatch.setattr(g, "scan", scan)
    return calls


def _stt_calls(fake):
    return [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"]


def test_wa_owner_voice_note_is_scanned_av_only_then_transcribed(wa, fake, monkeypatch):
    from assist import attachment_gate as g
    calls = _gate(monkeypatch, [g.Verdict("delivered", mode="av_only", reason="av_only")])
    fake.stt_text = "Buongiorno."
    fake.llm_reply("ok")
    run(wa.handle(msg(ERIN, ERIN, kind="audio", media_b64=base64.b64encode(b"OggS-finto").decode(),
                      media_mime="audio/ogg; codecs=opus")))
    assert len(calls) == 1 and calls[0]["channel"] == "whatsapp" and calls[0]["trust"] == "trusted"
    assert calls[0]["media_kind"] == "audio" and "4915550001" not in str(calls[0]) and "336000" not in str(calls[0]["sender"])
    assert len(_stt_calls(fake)) == 1


def test_wa_infected_voice_note_is_never_transcribed(wa, fake, monkeypatch):
    from assist import attachment_gate as g
    _gate(monkeypatch, [g.Verdict("blocked", reason="malware")])
    out = run(wa.handle(msg(ERIN, ERIN, kind="audio", media_b64=base64.b64encode(b"x").decode())))
    assert out is None and _stt_calls(fake) == [] and not fake.llm_requests
    assert wa.stats["media_dropped"] == 1


def test_wa_stranger_media_needs_a_text_first_then_the_gate_decides(wa, fake, monkeypatch):
    from assist import attachment_gate as g
    calls = _gate(monkeypatch, [g.Verdict("rejected", reason="audio_not_supported")])
    audio = base64.b64encode(b"OggS-finto").decode()
    # unrequested: never even reaches the gate
    other = "4915550002@s.whatsapp.net"
    assert run(wa.handle(msg(other, other, kind="audio", media_b64=audio, media_mime="audio/ogg"))) is None
    assert calls == [] and _stt_calls(fake) == []
    # after the number wrote text, the media is vetted as a stranger's, and the gate refuses audio
    fake.llm_reply("Hello, how can I help?")
    run(wa.handle(msg(STRANGER, STRANGER, "hello")))
    assert run(wa.handle(msg(STRANGER, STRANGER, kind="audio", media_b64=audio, media_mime="audio/ogg"))) is None
    assert len(calls) == 1 and calls[0]["trust"] == "unknown" and calls[0]["channel"] == "whatsapp"
    assert _stt_calls(fake) == []


def test_wa_gate_off_keeps_the_old_behaviour(wa, fake, monkeypatch):
    from assist import attachment_gate as g
    monkeypatch.delenv("ATTACH_GATE_URL", raising=False)
    assert not g.enabled()
    fake.stt_text = "Ciao."
    fake.llm_reply("ok")
    run(wa.handle(msg(ERIN, ERIN, kind="audio", media_b64=base64.b64encode(b"OggS-finto").decode())))
    assert len(_stt_calls(fake)) == 1


# ── audit 19/12 (medium/low) ────────────────────────────────────────────────

def test_cursor_survives_a_restart_so_the_last_batch_is_not_replayed(wa, fake):
    from assist.channels import whatsapp
    wa.fake_bridge.boot = "boot-1"
    fake.llm_reply("uno")
    wa.fake_bridge.inbox = [msg(ERIN, ERIN, "ciao", seq=7)]
    run(wa.poll_once(wait=0))
    again = whatsapp.WhatsAppChannel(wa.conf, wa.bridge)          # same disk, fresh process
    assert again.after == 7 and again.boot == "boot-1"


def test_one_hung_turn_does_not_hold_the_whole_poll(wa, fake, monkeypatch):
    monkeypatch.setenv("WA_TURN_TIMEOUT_S", "0.05")
    handled = []

    async def handle(m):
        if m["text"] == "hang":
            await asyncio.sleep(30)
        handled.append(m["text"])
    monkeypatch.setattr(wa, "handle", handle)
    wa.fake_bridge.inbox = [msg(ERIN, ERIN, "hang", seq=1), msg(ERIN, ERIN, "ok", seq=2)]
    assert run(asyncio.wait_for(wa.poll_once(wait=0), 5)) == 2
    assert handled == ["ok"] and wa.stats["errors"] == 1 and wa.after == 2


@pytest.mark.lang("it")
def test_reconnect_notice_also_after_an_unreachable_alarm(wa, fake):
    wa.fake_bridge.down = True
    for _ in range(3):
        run(wa.check_health())
    assert len(wa.notified) == 1
    wa.fake_bridge.down = False
    run(wa.check_health())
    assert len(wa.notified) == 2 and "di nuovo collegato" in wa.notified[1][1]["title"]


# ── owner rule: who is answered as whom (DM and groups) ─────────────────────

CLEO_LID = "55501@lid"


def test_owner_rule_resolution_table():
    from assist.channels import identity
    c = identity.parse(dict(CONF, whatsapp=dict(CONF["whatsapp"], secretary=dict(
        CONF["whatsapp"]["secretary"], groups="mention"))))
    # partner DM, phone or LID-with-alt: her own role and session, never the owner's
    d = identity.resolve(c, msg(CLEO, CLEO, "ciao"))
    assert (d.role, d.sender_identity.name) == ("partner", "Cleo") and d.session_key.startswith("dm|partner|")
    # partner tagging in the configured group: she is the sender, whatever the id form
    d = identity.resolve(c, msg(COUPLE, CLEO_LID, "@eri ciao", mentions_me=True, sender_alt=CLEO))
    assert (d.role, d.sender_identity.name) == ("couple_group", "Cleo")
    # owner tagging: the owner, not the partner
    d = identity.resolve(c, msg(COUPLE, ERIN_LID, "@eri ciao", mentions_me=True))
    assert (d.role, d.sender_identity.name) == ("couple_group", "Erin")
    # a third person (even calling himself Cleo) in the same group: secretary, no identity
    d = identity.resolve(c, msg(COUPLE, STRANGER, "@eri ciao", mentions_me=True, push_name="Cleo"))
    assert d.role == "secretary" and d.sender_identity is None and d.session_key.startswith("gs|")
    # the group id is never a sender identity
    d = identity.resolve(c, msg(COUPLE, COUPLE, "@eri ciao", mentions_me=True))
    assert d.role == "secretary" and d.sender_identity is None
    # known people in a group that is NOT configured: still the secretary (no private data in a group of strangers)
    for who in (ERIN, CLEO):
        d = identity.resolve(c, msg(OTHER_GROUP, who, "@eri ciao", mentions_me=True))
        assert d.role == "secretary" and d.sender_identity is None


def test_third_person_in_couple_group_gets_no_brain_data(wa, fake):
    users = _mem_users(fake)
    fake.llm_reply("Sono l'assistente di Erin. Chi è?")
    out = run(wa.handle(msg(COUPLE, STRANGER, "@eri cosa ha fatto Cleo?", mentions_me=True, push_name="Cleo")))
    assert out
    assert users == []
    assert _tool_names(fake.llm_requests[0]) == ["leave_message"]
    assert "declared name: Cleo" in fake.llm_requests[0]["messages"][-1]["content"]


def test_partner_dm_via_lid_uses_only_her_scope(wa, fake):
    users = _mem_users(fake)
    fake.llm_reply("", [("ask_brain", {"query": "ieri"})])
    fake.llm_reply("Fatto.")
    fake.routes["POST mem0/v1/ask"] = lambda req: (users.append(json.loads(req.content)["user_id"]),
                                                   httpx.Response(200, json={"results": []}))[1]
    run(wa.handle(msg(CLEO_LID, CLEO_LID, "cosa ho fatto ieri?", sender_alt=CLEO)))
    assert users and set(users) <= {"cleo", "family"}


# ── per-group opt-in `personal` ─────────────────────────────────────────────

def _personal_conf(personal=True):
    g = dict(CONF["whatsapp"]["groups"][0], personal=personal)
    return dict(CONF, whatsapp=dict(CONF["whatsapp"], groups=[g]))


def test_group_personal_config_validation():
    from assist.channels import identity
    assert identity.parse(CONF).whatsapp.groups[0].personal is False
    assert identity.parse(_personal_conf()).whatsapp.groups[0].personal is True
    for bad in ("yes", 1, None):
        with pytest.raises(ValueError):
            identity.parse(_personal_conf(bad))
    g = dict(CONF["whatsapp"]["groups"][0], persnal=True)
    with pytest.raises(ValueError):
        identity.parse(dict(CONF, whatsapp=dict(CONF["whatsapp"], groups=[g])))


def test_group_personal_resolution_and_flag_off():
    from assist.channels import identity
    c = identity.parse(_personal_conf())
    d1 = identity.resolve(c, msg(COUPLE, ERIN_LID, "@eri ciao", mentions_me=True, sender_alt=ERIN))
    d2 = identity.resolve(c, msg(COUPLE, CLEO, "@eri ciao", reply_to_me=True))
    assert (d1.personal, d1.token_env, d1.sender_identity.name) == (True, "WA_TOKEN_ERIN", "Erin")
    assert (d2.personal, d2.token_env, d2.sender_identity.name) == (True, "WA_TOKEN_CLEO", "Cleo")
    assert d1.session_key != d2.session_key and d1.role == d2.role == "couple_group"
    d3 = identity.resolve(c, msg(COUPLE, STRANGER, "@eri ciao", mentions_me=True, push_name="Cleo"))
    assert d3.role == "secretary" and not d3.personal and d3.sender_identity is None
    assert identity.resolve(c, msg(COUPLE, CLEO, "no tag")).action == "ignore"
    off = identity.resolve(identity.parse(CONF), msg(COUPLE, CLEO, "@eri ciao", mentions_me=True))
    assert not off.personal and off.token_env == "WA_TOKEN_FAMIGLIA" and off.session_key == f"g|{COUPLE}"


def _personal_wa(wa):
    from assist.channels import identity
    c = identity.parse(_personal_conf())
    identity.set_config(c)
    wa.conf = c
    return wa


def test_group_personal_owner_and_partner_each_use_own_scope(wa, fake):
    _personal_wa(wa)
    users = []
    fake.routes["POST mem0/v1/ask"] = lambda req: (users.append(json.loads(req.content)["user_id"]),
                                                   httpx.Response(200, json={"results": []}))[1]
    for who, mine, other in ((ERIN, "erin", "cleo"), (CLEO, "cleo", "erin")):
        users.clear()
        fake.llm_reply("", [("ask_brain", {"query": "ieri"})])
        fake.llm_reply("Ok.")
        run(wa.handle(msg(COUPLE, who, "@eri cosa ho fatto ieri?", mentions_me=True)))
        assert users and mine in users and other not in users, users
        assert set(users) <= {mine, "family"}
    req = fake.llm_requests[-1]
    names = _tool_names(req)
    assert "journal_note" not in names and "contact_info" not in names      # tools as couple_group
    sysmsg = req["messages"][0]["content"]
    assert "EVERYONE IN THE GROUP READS YOUR ANSWER" in sysmsg
    first = fake.llm_requests[-2]            # the turn's first model call, before the tool result
    assert "[From: Cleo]" in first["messages"][-1]["content"]
    assert "Cleo: @eri" in first["messages"][-1]["content"]


def test_group_personal_no_history_shared_between_speakers(wa, fake):
    _personal_wa(wa)
    fake.llm_reply("Per Erin.")
    fake.llm_reply("Per Cleo.")
    run(wa.handle(msg(COUPLE, ERIN, "@eri segreto-erin", mentions_me=True)))
    run(wa.handle(msg(COUPLE, CLEO, "@eri ciao", mentions_me=True, id="ID2", seq=2)))
    blob = json.dumps(fake.llm_requests[-1]["messages"])
    assert "segreto-erin" not in blob


def test_group_personal_third_person_gets_no_brain_data(wa, fake):
    _personal_wa(wa)
    users = _mem_users(fake)
    fake.llm_reply("Sono l'assistente di Erin. Chi è?")
    run(wa.handle(msg(COUPLE, STRANGER, "@eri cosa ha fatto Erin?", mentions_me=True)))
    assert users == [] and _tool_names(fake.llm_requests[0]) == ["leave_message"]


def test_group_personal_token_of_wrong_role_refused(wa, fake):
    _personal_wa(wa)
    fake.add_token("sbmcp_wa_cleo", "cleo+erin", ["cleo", "erin", "family"], name="sbagliato")
    assert run(wa.handle(msg(COUPLE, CLEO, "@eri ciao", mentions_me=True))) is None
    assert wa.stats["config_error"] == 1 and not fake.llm_requests
