# SPDX-License-Identifier: MPL-2.0
"""Check-ins (generic) and the ERI Health therapy tools built on them.

The hard rule under test: a check-in goes ONLY to its owner, on the owner's
own channel, resolved at every send; nothing a model or a prescription says
can change the recipient. WhatsApp is the fake bridge of test_channels.py.
"""
import asyncio
import copy
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from test_channels import CLEO, COUPLE, CONF, ERIN, ERIN_LID, STRANGER, Bridge, msg

from assist import checkins
from assist.auth import Principal
from assist.tools import CANONICAL, REGISTRY, ToolContext

TZ = ZoneInfo("Europe/Paris")
T0 = 1_800_000_000.0


def run(c):
    return asyncio.run(c)


def conf_with(**over):
    c = copy.deepcopy(CONF)
    c["whatsapp"]["identities"][1]["user_id"] = "cleo"
    for k, v in over.items():
        c["whatsapp"][k] = v
    return c


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for t in ("checkins", "checkin_series", "checkin_sends"):
        checkins._rows(f"DELETE FROM {t}")
    monkeypatch.setenv("CHECKINS_MODE", "live")
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    from assist import push
    push.reset()
    yield
    push.reset()


@pytest.fixture
def wa(fake, monkeypatch):
    """The WhatsApp channel with Erin (owner) and Cleo (partner, user_id
    cleo), the couple group and the secretary — as in production."""
    from assist.channels import identity, whatsapp
    monkeypatch.setenv("WA_TOKEN_ERIN", "sbmcp_wa_erin")
    monkeypatch.setenv("WA_TOKEN_CLEO", "sbmcp_wa_cleo")
    monkeypatch.setenv("WA_TOKEN_FAMIGLIA", "sbmcp_wa_family")
    fake.add_token("sbmcp_wa_erin", "erin+family", ["erin", "family"], name="wa-erin")
    fake.add_token("sbmcp_wa_cleo", "cleo+family", ["cleo", "family"], name="wa-cleo")
    conf = identity.parse(conf_with())
    identity.set_config(conf)
    bridge = Bridge(fake)
    ch = whatsapp.WhatsAppChannel(conf, whatsapp.Bridge("http://wa:3000", "bridge-token-0123456789"))
    ch.bridge_state = {"state": "connected"}
    ch.fake_bridge = bridge
    monkeypatch.setattr(whatsapp, "CHANNEL", ch)
    yield ch
    identity.set_config(None)


def reconfigure(wa, raw):
    from assist.channels import identity
    wa.conf = identity.parse(raw)


def series(owner="erin", due=T0, n=1, channel="auto", nudges=(900, 1800)):
    return checkins.create_series(owner, "terapia", "Amoxicillina 1 g",
                                  [{"due_at": due + i * 43200, "text": f"💊 dose {i}"} for i in range(n)],
                                  channel=channel, nudges=nudges)


def sent_to(wa):
    return [m["chat"] for m in wa.fake_bridge.sent]


# ── the recipient ────────────────────────────────────────────────────────────

def test_tool_schemas_have_no_recipient():
    banned = {"to", "recipient", "destinatario", "numero", "telefono", "phone", "jid", "chat", "user", "user_id",
              "utente", "persona", "contatto", "contact", "gruppo", "group", "email"}
    for name in ("terapia_pianifica", "aderenza_terapia", "terapia_annulla"):
        t = REGISTRY[name]
        props = set(t.parameters.get("properties", {}))
        assert not props & banned, (name, props & banned)
        assert name not in CANONICAL                      # never offered to plain ERI
    import inspect
    assert not {"to", "recipient", "chat", "jid", "phone"} & set(inspect.signature(checkins.create_series).parameters)
    cols = {r["name"] for r in checkins._rows("PRAGMA table_info(checkins)")}
    assert not {"recipient", "chat", "jid", "phone", "to"} & cols


def test_own_route_per_person(wa, fake):
    r = run(checkins.own_route("erin"))
    assert r.channel == "whatsapp" and r.target == ERIN and r.masked == "+33•••••••01"
    r = run(checkins.own_route("cleo"))
    assert r.channel == "whatsapp" and r.target == CLEO
    for who in ("family", "assistant", "secretary", "nessuno", "../x", ""):
        with pytest.raises(checkins.Refused):
            run(checkins.own_route(who))


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_ambiguous_or_shared_numbers_are_refused(wa):
    from assist.channels import identity
    c = conf_with()
    c["whatsapp"]["identities"].append({"name": "Altro", "role": "partner", "ids": [STRANGER],
                                        "token_env": "WA_TOKEN_CLEO", "user_id": "erin"})
    reconfigure(wa, c)
    with pytest.raises(checkins.Refused, match="ambiguo"):
        run(checkins.own_route("erin", "whatsapp"))
    # the same number on two identities: the config parser already refuses it…
    c = conf_with()
    c["whatsapp"]["identities"][1]["ids"] = [CLEO, ERIN]
    with pytest.raises(ValueError):
        identity.parse(c)
    # …and the check-ins refuse it too, should it ever get through
    reconfigure(wa, conf_with())
    wa.conf.whatsapp.identities[1].ids.append(ERIN)
    with pytest.raises(checkins.Refused, match="altra identità"):
        run(checkins.own_route("erin", "whatsapp"))
    c = conf_with()
    c["whatsapp"]["identities"][0]["ids"] = [ERIN_LID]               # no personal number at all
    reconfigure(wa, c)
    with pytest.raises(checkins.Refused, match="numero personale"):
        run(checkins.own_route("erin", "whatsapp"))


def test_scheduled_send_goes_to_the_owners_own_jid_only(wa):
    series("erin")
    series("cleo")
    run(checkins.sweep(T0 + 1))
    assert sorted(sent_to(wa)) == sorted([ERIN, CLEO])
    texts = {m["chat"]: m["text"] for m in wa.fake_bridge.sent}
    assert COUPLE not in texts and STRANGER not in texts
    audit = checkins.sends("erin")
    assert audit[0]["channel"] == "whatsapp" and audit[0]["recipient"] == "+33•••••••01" and audit[0]["ok"] == 1
    assert ERIN not in json.dumps(audit)                             # masked, always
    assert all(r["owner"] == "cleo" for r in checkins.sends("cleo"))


def test_cleos_therapy_never_messages_erin(wa):
    series("cleo", n=3)
    for k in range(0, 4 * 43200, 600):
        run(checkins.sweep(T0 + k))
    assert set(sent_to(wa)) == {CLEO}


def test_changed_mapping_means_no_send(wa):
    s = series("erin")
    c = conf_with()
    c["whatsapp"]["identities"] = c["whatsapp"]["identities"][1:]      # Erin's identity removed
    reconfigure(wa, c)
    run(checkins.sweep(T0 + 1))
    assert wa.fake_bridge.sent == []
    item = checkins.items_of("erin", s["id"])[0]
    assert item["status"] == "blocked" and "non inviata" in item["note"]
    assert checkins.sends("erin")[0]["ok"] == 0 and "refused" in checkins.sends("erin")[0]["error"]


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_dry_run_records_masked_recipient_and_sends_nothing(client, fake, wa, monkeypatch):
    monkeypatch.setenv("CHECKINS_MODE", "dry_run")
    series("erin")
    run(checkins.sweep(T0 + 1))
    assert wa.fake_bridge.sent == []
    a = checkins.sends("erin")[0]
    assert a["mode"] == "dry_run" and a["recipient"] == "+33•••••••01" and a["ok"] == 0
    fake.add_token("sbmcp_e", "erin", ["erin"], name="app-erin")
    r = client.get("/v1/checkins/preview", headers={"Authorization": "Bearer sbmcp_e"})
    assert r.json() == {"user_id": "erin", "mode": "dry_run", "channel": "whatsapp", "recipient": "+33•••••••01"}
    fake.add_token("sbmcp_f", "family", ["family"], name="app-family")
    r = client.get("/v1/checkins/preview", headers={"Authorization": "Bearer sbmcp_f"})
    assert r.json()["channel"] is None and "persona" in r.json()["refused"]


def test_push_only_person_gets_their_own_push(wa, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    c = conf_with()
    c["whatsapp"]["identities"] = c["whatsapp"]["identities"][:1]      # Cleo not on WhatsApp
    reconfigure(wa, c)
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": "cleo", "device_id": "d-c", "instance": "", "app": "tasks", "endpoint": "https://ntfy.example.com/upC?up=1",
         "updated": 1, "created": 1},
        {"user_id": "erin", "device_id": "d-e", "instance": "", "app": "tasks", "endpoint": "https://ntfy.example.com/upE?up=1",
         "updated": 1, "created": 1}]}))
    got = {"C": [], "E": []}
    fake.routes["POST ntfy.example.com/upC"] = lambda r: (got["C"].append(r.content), httpx.Response(200))[1]
    fake.routes["POST ntfy.example.com/upE"] = lambda r: (got["E"].append(r.content), httpx.Response(200))[1]
    series("cleo")
    run(checkins.sweep(T0 + 1))
    assert len(got["C"]) == 1 and got["E"] == [] and wa.fake_bridge.sent == []
    assert checkins.sends("cleo")[0]["channel"] == "push"


# ── the nudge state machine ─────────────────────────────────────────────────

@pytest.mark.lang("it")      # asserts the Italian server texts
def test_unanswered_is_nudged_then_missed(wa):
    s = series("erin")
    for t in (1, 899, 901, 1801, 1802, 1800 + 899):
        run(checkins.sweep(T0 + t))
    assert len(wa.fake_bridge.sent) == 3                                 # at 0, +15, +30
    assert "Te lo richiedo" in wa.fake_bridge.sent[1]["text"]
    run(checkins.sweep(T0 + 1800 + 901))
    item = checkins.items_of("erin", s["id"])[0]
    assert item["status"] == "missed" and item["note"] == "non confermata"
    run(checkins.sweep(T0 + 10_000))
    assert len(wa.fake_bridge.sent) == 3


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_yes_on_whatsapp_stops_the_nudges(wa):
    s = series("erin")
    run(checkins.sweep(T0 + 1))
    ack = run(wa.handle(msg(ERIN, ERIN, "sì presa")))
    assert ack and "Segnato" in ack
    item = checkins.items_of("erin", s["id"])[0]
    assert item["status"] == "answered" and item["answer"] == "yes"
    run(checkins.sweep(T0 + 2000))
    assert sent_to(wa).count(ERIN) == 2                               # the question and the ack only


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_snooze_then_answer(wa, monkeypatch):
    s = series("erin")
    run(checkins.sweep(T0 + 1))
    real = time.time
    monkeypatch.setattr(checkins.time, "time", lambda: T0 + 60)
    ack = run(wa.handle(msg(ERIN, ERIN, "rimanda")))
    monkeypatch.setattr(checkins.time, "time", real)
    assert "15 minuti" in ack
    assert checkins.items_of("erin", s["id"])[0]["status"] == "snoozed"
    run(checkins.sweep(T0 + 60 + 899))
    assert len([m for m in wa.fake_bridge.sent if m["chat"] == ERIN and "dose" in m["text"]]) == 1
    run(checkins.sweep(T0 + 60 + 901))
    assert len([m for m in wa.fake_bridge.sent if m["chat"] == ERIN and "dose" in m["text"]]) == 2


def test_other_people_cannot_answer_and_ordinary_messages_go_to_the_model(wa, fake):
    s = series("erin")
    run(checkins.sweep(T0 + 1))
    # Cleo's «sì» answers nothing of Erin's (and she has nothing open)
    assert run(checkins.inbound_reply("cleo", CLEO, "sì", T0 + 5)) is None
    # a stranger, the couple group, Erin's id written in another chat: nothing
    assert run(checkins.inbound_reply("erin", COUPLE, "sì", T0 + 5)) is None
    assert run(checkins.inbound_reply("erin", STRANGER, "sì", T0 + 5)) is None
    assert checkins.items_of("erin", s["id"])[0]["status"] == "waiting"
    # a real question is not swallowed
    assert checkins.classify("sì ma che ore sono a Tokyo adesso e che tempo fa domani?") is None
    assert checkins.classify("ok") == "yes" and checkins.classify("no") == "no"


def test_cancel_and_pause(wa):
    s = series("erin", n=4)
    checkins.set_series_status("erin", s["id"], "paused", now=T0 - 10)
    run(checkins.sweep(T0 + 1))
    assert wa.fake_bridge.sent == []
    checkins.set_series_status("erin", s["id"], "active", now=T0 + 43200 + 10)   # dose 0 and 1 are past
    st = [c["status"] for c in checkins.items_of("erin", s["id"])]
    assert st == ["cancelled", "cancelled", "scheduled", "scheduled"]
    checkins.set_series_status("erin", s["id"], "cancelled")
    run(checkins.sweep(T0 + 10 * 43200))
    assert wa.fake_bridge.sent == []
    assert checkins.set_series_status("cleo", s["id"], "active") == 0      # not hers


def test_answer_endpoint_is_owner_only(client, fake, wa):
    s = series("erin")
    run(checkins.sweep(T0 + 1))
    cid = checkins.items_of("erin", s["id"])[0]["id"]
    fake.add_token("sbmcp_c", "cleo", ["cleo"], name="app-cleo")
    fake.add_token("sbmcp_e", "erin", ["erin"], name="app-erin")
    r = client.post(f"/v1/checkins/{cid}/answer", json={"answer": "yes"}, headers={"Authorization": "Bearer sbmcp_c"})
    assert r.status_code == 404
    r = client.post(f"/v1/checkins/{cid}/answer", json={"answer": "yes"}, headers={"Authorization": "Bearer sbmcp_e"})
    assert r.status_code == 200 and r.json()["status"] == "answered"
    r = client.get("/v1/checkins", headers={"Authorization": "Bearer sbmcp_c"})
    assert r.json()["series"] == [] and r.json()["sends"] == []


# ── therapy tools ───────────────────────────────────────────────────────────

def _ctx(user="erin", text="", turn="t1"):
    return ToolContext(principal=Principal(user_id=user, scopes=(user,), token_name="t", declared_scope=user),
                       user_text=text, turn_id=turn)


def test_build_plan():
    from assist.tools import terapia
    now = datetime(2026, 10, 13, 12, 0, tzinfo=TZ)
    p = terapia.build_plan({"farmaco": "Amoxicillina", "dose": "1 g", "volte_al_giorno": 2, "giorni": 3}, now)
    assert len(p["dosi"]) == 6 and p["dosi"][0].startswith("2026-10-13T20:00") \
        and p["dosi"][-1].startswith("2026-10-16T08:00")
    p = terapia.build_plan({"farmaco": "X", "dose": "1 cp", "orari": ["8.00", "14:00", "20h00"], "giorni": 1}, now)
    assert len(p["dosi"]) == 3
    assert "va chiarito" in terapia.build_plan({"farmaco": "X", "dose": "?", "dubbi": "dose illeggibile",
                                                "giorni": 3, "volte_al_giorno": 1}, now)["error"]
    assert "durata" in terapia.build_plan({"farmaco": "X", "dose": "1", "volte_al_giorno": 1}, now)["error"]
    assert "orari" in terapia.build_plan({"farmaco": "X", "dose": "1", "giorni": 2}, now)["error"]
    hid = dict(p, nascondi_nome=True)
    assert terapia.dose_text(hid, now) == "💊 Promemoria terapia delle 12:00"
    assert "Amoxicillina" not in terapia.dose_text(hid, now)


def test_therapy_plan_needs_confirmation_then_creates_for_caller_only(wa, fake):
    posted = []
    fake.routes["POST mem0/v1/calendar/events"] = lambda req: (
        posted.append(json.loads(req.content)), httpx.Response(200, json={"uid": f"ev{len(posted)}"}))[1]
    tool = REGISTRY["terapia_pianifica"].handler
    args = {"farmaco": "Amoxicillina", "dose": "1 g", "volte_al_giorno": 2, "giorni": 3,
            "istruzioni": "a stomaco pieno", "task": False}
    ctx = _ctx(text="devo prendere l'amoxicillina 2 volte al giorno per 3 giorni")
    out = run(tool(ctx, args))
    assert "DRAFT" in out and "| Amoxicillina | 1 g |" in out and "+33•••••••01" in out
    assert checkins.list_series("erin") == [] and posted == []
    cid = ctx.confirm["id"]
    assert "expired" in run(tool(_ctx("cleo", "sì", "t2"), {"confirm_id": cid}))   # not Cleo's draft
    out = run(tool(_ctx(text="sì", turn="t2"), {"confirm_id": cid}))
    assert out.startswith("Terapia impostata") and "solo a te" in out
    ss = checkins.list_series("erin")
    assert len(ss) == 1 and len(checkins.items_of("erin", ss[0]["id"])) == 6
    assert checkins.list_series("cleo") == []
    assert len(posted) == 6 and all(p["user_id"] == "erin" and p["alarm_minutes"] == 0 for p in posted)
    assert posted[0]["summary"] == "💊 Amoxicillina 1 g"
    # adherence, then «l'ho presa»
    out = run(REGISTRY["aderenza_terapia"].handler(_ctx(text="come va"), {}))
    assert "ancora da fare 6" in out
    # cancel: future events removed from HIS calendar
    deleted = []
    fake.routes["DELETE mem0/v1/calendar/events/ev1"] = lambda req: (
        deleted.append(req.url.params["user_id"]), httpx.Response(200, json={"deleted": "ev1"}))[1]
    for i in range(2, 7):
        fake.routes[f"DELETE mem0/v1/calendar/events/ev{i}"] = lambda req: (
            deleted.append(req.url.params["user_id"]), httpx.Response(200, json={}))[1]
    out = run(REGISTRY["terapia_annulla"].handler(_ctx(text="annulla"), {"terapia": "amoxi"}))
    assert "annullata" in out and set(deleted) <= {"erin"}


def test_therapy_refused_without_own_channel(wa, fake):
    out = run(REGISTRY["terapia_pianifica"].handler(_ctx("family", "x"), {
        "farmaco": "X", "dose": "1", "volte_al_giorno": 1, "giorni": 2}))
    assert "Non posso impostare" in out and "mai ad altri" in out
    c = conf_with()
    c["whatsapp"]["identities"] = []
    reconfigure(wa, c)
    out = run(REGISTRY["terapia_pianifica"].handler(_ctx("erin", "x"), {
        "farmaco": "X", "dose": "1", "volte_al_giorno": 1, "giorni": 2}))
    assert "Non posso impostare" in out and checkins.list_series("erin") == []


def test_mark_taken_from_chat(wa):
    s = series("erin", due=time.time() - 60)
    run(checkins.sweep(time.time()))
    out = run(REGISTRY["aderenza_terapia"].handler(_ctx(text="l'ho presa"), {"segna": "presa"}))
    assert "Segnata come presa" in out
    assert checkins.items_of("erin", s["id"])[0]["answer"] == "yes"
    assert "Nessuna dose" in run(REGISTRY["aderenza_terapia"].handler(_ctx("cleo", "presa"), {"segna": "presa"}))


def test_emoji_replies_are_recognised():
    for e in ("✅", "👍", "👍 grazie", "✅ preso", "✔️", "✔"):
        assert checkins.classify(e) == "yes", e
    assert checkins.classify("❌") == "no"
    assert checkins.classify("okkei") is None and checkins.classify("nono grazie") is None


def test_short_yes_after_another_reply_is_not_the_checkin_answer(wa):
    s = series("erin")
    run(checkins.sweep(T0 + 1))
    # ERI asked something else in the same chat after the check-in: «sì» is for that
    assert run(checkins.inbound_reply("erin", ERIN, "sì", T0 + 600, last_reply_at=T0 + 300)) is None
    assert run(checkins.inbound_reply("erin", ERIN, "no", T0 + 600, last_reply_at=T0 + 300)) is None
    assert checkins.items_of("erin", s["id"])[0]["status"] == "waiting"
    # nothing said since the check-in: it still answers it
    assert run(checkins.inbound_reply("erin", ERIN, "sì", T0 + 600, last_reply_at=T0 - 5))
    assert checkins.items_of("erin", s["id"])[0]["status"] == "answered"
