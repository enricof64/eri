# SPDX-License-Identifier: AGPL-3.0-only
"""Proactive ERI (SPEC §164): event inbox, stage-1 rules, batched and
budgeted stage 2, quiet hours, the GPU lane, actions, digest, API, and the
noise of a simulated day. Fake LLM, fake notifications, no network."""
import asyncio
import hashlib
import hmac
import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from assist import approvals, internal, llm, notify
from conftest import bearer
from assist.proactive import engine, prefs, rules, sources, store

TZ = ZoneInfo("Europe/Paris")
U = "erin"
INFRA = "infra-secret-test"


def at(h, m=0, day=10):
    return datetime(2026, 3, day, h, m, tzinfo=TZ).timestamp()


class LLM:
    """Fake model: answers by schema name, counts calls and tokens."""

    def __init__(self):
        self.calls = []
        self.fail = False

    async def __call__(self, messages, max_tokens, rf):
        name = rf["json_schema"]["name"]
        user = messages[-1]["content"]
        self.calls.append((name, user))
        if self.fail:
            from assist.errors import ApiError
            raise ApiError(502, "llm.error", "down")
        items = re.findall(r"^#(\d+) (.*)$", user, re.M)
        if name == "mail":
            out = {"items": []}
            for n, _ in items:
                block = user.split(f"#{n} ", 1)[1].split("\n#", 1)[0]
                imp = "URGENT-TEST" in block or "vip@" in block
                out["items"].append({"n": int(n), "important": imp, "summary": f"riassunto {n}",
                                     "reply": imp and "?" in block, "draft": "Grazie, ci sentiamo." if imp else ""})
        elif name == "documents":
            out = {"items": []}
            for n, title in items:
                dl = ""
                if "bolletta" in title.lower():
                    dl = "2026-03-20"
                elif "contratto" in title.lower():
                    dl = "2026-09-01"
                out["items"].append({"n": int(n), "category": "bolletta" if dl else "lettera",
                                     "what": f"documento {n}", "deadline": dl, "amount": "42 EUR" if dl else ""})
        else:
            fix = "litellm" in user.lower()
            out = {"what": "Il servizio non risponde.", "cause": "Processo bloccato.",
                   "fix": "Riavviarlo." if fix else "Controllare i log.",
                   "action_verb": "restart" if fix else "", "action_arg": "litellm" if fix else ""}
        text = json.dumps(out)
        prompt = sum(len(m["content"]) for m in messages) // 4
        return text, {"prompt_tokens": prompt, "completion_tokens": len(text) // 4}


class Sent:
    def __init__(self):
        self.items = []

    async def __call__(self, uid, payload, channel=None, *, category=None, source=None, **kw):
        self.items.append({"user": uid, "category": category, "source": source, **payload})
        return notify.DeliveryResult(user_id=uid, category=category or "job", requested="push", delivered=True,
                                     channels={"push": {"ok": True}})


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PROACTIVE_STORE", str(tmp_path / "pro.sqlite"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    store._READY.clear()
    fake_llm, sent = LLM(), Sent()
    monkeypatch.setattr(engine, "_llm", fake_llm)
    monkeypatch.setattr(notify, "notify", sent)
    monkeypatch.setattr(engine, "infra_user", lambda: U)
    monkeypatch.setattr(engine, "_ops_ready", lambda: False)
    llm.reset_admission()
    yield fake_llm, sent
    llm.reset_admission()


def put(**fields):
    return asyncio.run(prefs.put(U, fields))


def mail_h(frm, subject, *, mid=None, refs="", **extra):
    h = {"from": frm, "subject": subject, "message-id": mid or f"<{hashlib.sha1((frm + subject).encode()).hexdigest()[:10]}@example.com>"}
    if refs:
        h["references"] = refs
    h.update({k.replace("_", "-"): v for k, v in extra.items()})
    return h


# ── stage 1 rules ───────────────────────────────────────────────────────────

def test_mail_rules_drop_most_and_keep_people():
    p = {**prefs.DEFAULTS, "vip_senders": ["vip@example.com"], "deny_senders": ["@spammy.example"],
         "important_keywords": ["fattura"]}
    own = ("me@example.com",)
    cases = [
        (mail_h("Me <me@example.com>", "nota"), "drop"),
        (mail_h("x@spammy.example", "ciao"), "drop"),
        (mail_h("Vip <vip@example.com>", "Offerta speciale"), "vip"),
        (mail_h("a@example.org", "win", x_spam_flag="YES"), "drop"),
        (mail_h("news@shop.example", "Novità", list_unsubscribe="<mailto:u@shop.example>"), "drop"),
        (mail_h("sales@shop.example", "Saldi: 30% sconto"), "drop"),
        (mail_h("noreply@forge.example", "Run failed"), "digest"),
        (mail_h("noreply@utility.example", "La tua fattura è pronta"), "triage"),
        (mail_h("Bob <bob@example.net>", "Cena sabato?"), "triage"),
    ]
    for h, want in cases:
        assert rules.mail(h, p, own)[0] == want, (h, rules.mail(h, p, own))


def test_thread_key_groups_a_thread():
    root = "<root@example.com>"
    a = rules.thread_key(mail_h("b@example.net", "Piano", mid=root), "x")
    b = rules.thread_key(mail_h("b@example.net", "Re: Piano", mid="<2@example.com>", refs=root), "y")
    c = rules.thread_key({"from": "b@example.net", "subject": "Piano", "in-reply-to": root}, "z")
    assert a == b == c == root


def test_infra_rules_resolve_digest_benign_critical():
    p = {**prefs.DEFAULTS, "infra_benign": ["temperatura"], "infra_critical": ["raid"]}
    assert rules.infra({"event_type": "up", "job": "x"}, p)["verdict"] == "resolve"
    assert rules.infra({"name": "x", "status": "ok"}, p)["verdict"] == "resolve"
    d = rules.infra({"event_type": "down", "job": "Backup"}, p)
    assert d["verdict"] == "triage" and d["key"] == "hc:backup"
    assert rules.infra({"name": "diun", "status": "new", "source": "diun", "output": "img:1.2"}, p)["verdict"] == "digest"
    assert rules.infra({"message": "temperatura alta 71C"}, p)["verdict"] == "digest"
    assert rules.infra({"message": "RAID degradato"}, p)["severity"] == "critical"
    # numbers do not split an alert: 91 % and 92 % are the same event
    assert rules.infra({"message": "disco al 91%"}, p)["key"] == rules.infra({"message": "disco al 92%"}, p)["key"]


def test_quiet_hours_and_conflicts():
    d = datetime(2026, 3, 10, 23, 0, tzinfo=TZ)
    assert rules.in_quiet(d, "22:30", "07:30") and not rules.in_quiet(d.replace(hour=12), "22:30", "07:30")
    assert rules.quiet_end(d, "22:30", "07:30") == datetime(2026, 3, 11, 7, 30, tzinfo=TZ)
    evs = [{"summary": "A", "start": "2026-03-10T10:00:00+01:00", "end": "2026-03-10T11:00:00+01:00"},
           {"summary": "B", "start": "2026-03-10T10:30:00+01:00", "end": "2026-03-10T11:30:00+01:00"},
           {"summary": "C", "start": "2026-03-10T12:00:00+01:00", "end": "2026-03-10T13:00:00+01:00"},
           {"summary": "Ferie", "start": "2026-03-10", "all_day": True}]
    assert [(a["summary"], b["summary"]) for a, b in rules.conflicts(evs, TZ)] == [("A", "B")]


# ── inbox: dedup and coalescing ─────────────────────────────────────────────

def test_thread_and_flapping_check_are_one_event(env):
    put(sources={"mail": True})
    p = prefs.get(U)
    root = "<t1@example.com>"
    engine.ingest_mail(U, p, "box", "1", mail_h("Bob <bob@example.net>", "Piano", mid=root), "uno", now=at(9))
    ev, how = engine.ingest_mail(U, p, "box", "2", mail_h("Bob <bob@example.net>", "Re: Piano", mid="<2@x>", refs=root),
                                 "due", now=at(9, 5))
    assert how == "coalesced" and ev["count"] == 2 and len(store.queued(U, "mail")) == 1
    down = {"event_type": "down", "job": "nightly"}
    assert engine.ingest_infra(down, now=at(9))["status"] == "queued"
    assert engine.ingest_infra(down, now=at(9, 1))["status"] == "coalesced"
    # «up» before the diagnosis window: closed, nothing pushed, no LLM
    assert engine.ingest_infra({"event_type": "up", "job": "nightly"}, now=at(9, 2))["status"] == "resolved"
    fake_llm, sent = env
    asyncio.run(engine.stage2(U, prefs.get(U), at(9, 10)))
    assert not [c for c in fake_llm.calls if c[0] == "infra"] and not sent.items


def test_handled_alert_within_cooldown_is_counted_not_repushed(env):
    fake_llm, sent = env
    put()
    engine.ingest_infra({"event_type": "down", "job": "disk"}, now=at(10))
    asyncio.run(engine.stage2(U, prefs.get(U), at(10, 5)))
    assert len(sent.items) == 1 and len(fake_llm.calls) == 1
    out = engine.ingest_infra({"event_type": "down", "job": "disk"}, now=at(12))
    assert out["status"] == "handled"
    asyncio.run(engine.stage2(U, prefs.get(U), at(12, 10)))
    assert len(sent.items) == 1 and len(fake_llm.calls) == 1
    assert store.get(out["event_id"])["count"] == 2


# ── infra diagnosis and the approve button ──────────────────────────────────

def test_infra_diagnosis_one_notification_with_approval(env, monkeypatch):
    fake_llm, sent = env
    put()
    made = []

    async def fake_create(p, channel, sid, verb, arg, *, title="", body=""):
        made.append({"verb": verb, "arg": arg, "title": title, "body": body, "user": p.user_id})
        return {"status": "created", "row": {"id": "a" * 32}}
    monkeypatch.setattr(approvals, "create", fake_create)
    monkeypatch.setattr(approvals, "available", lambda: True)
    engine.ingest_infra({"name": "litellm", "status": "failed", "source": "cron", "output": "litellm timeout"},
                        now=at(11))
    asyncio.run(engine.stage2(U, prefs.get(U), at(11, 1)))
    assert made == [] and not fake_llm.calls          # not before the 3-minute window
    asyncio.run(engine.stage2(U, prefs.get(U), at(11, 4)))
    assert len(made) == 1 and made[0]["verb"] == "restart" and made[0]["arg"] == "litellm"
    assert "Cosa è successo" in made[0]["body"] and "Causa probabile" in made[0]["body"]
    assert sent.items == []                            # the approval card IS the one notification
    ev = store.queued(U) or store.day_events(U, at(0), at(23))
    assert ev[0]["action"]["kind"] == "fix" and ev[0]["action"]["approval_id"] == "a" * 32


def test_infra_without_fix_is_a_plain_diagnosis_and_invalid_fix_ignored(env, monkeypatch):
    fake_llm, sent = env
    put()

    async def bad(messages, max_tokens, rf):
        return json.dumps({"what": "w", "cause": "c", "fix": "f", "action_verb": "rm", "action_arg": "-rf"}), {}
    monkeypatch.setattr(engine, "_llm", bad)
    monkeypatch.setattr(approvals, "available", lambda: True)
    engine.ingest_infra({"message": "qualcosa non va", "title": "Avviso"}, now=at(11))
    asyncio.run(engine.stage2(U, prefs.get(U), at(11, 5)))
    assert len(sent.items) == 1 and sent.items[0]["body"].startswith("Cosa è successo: w")


def test_infra_facts_use_read_only_checks(env, monkeypatch):
    from assist.tools import ops
    ran = []

    async def runner(argv, timeout):
        ran.append(argv[-1])
        return 0, b"running", b""
    monkeypatch.setattr(engine, "_ops_ready", lambda: True)
    monkeypatch.setattr(ops, "RUNNER", runner)
    out = asyncio.run(engine.facts({"title": "Problema: litellm", "body": "litellm non risponde"}))
    assert ran == ["checks", "status litellm", "container-logs litellm 40"] and "running" in out
    assert not any(v in " ".join(ran) for v in ops.WRITE_VERBS if v != "restart") and "restart" not in ran


def test_agent_reply_is_parsed():
    d = engine.parse_agent("Cosa è successo: giù\nCausa probabile: OOM\nCorrezione proposta: riavvio\n"
                           "Azione: restart litellm")
    assert d == {"what": "giù", "cause": "OOM", "fix": "riavvio", "action_verb": "restart", "action_arg": "litellm"}


# ── batching, budget, quiet hours, GPU lane ─────────────────────────────────

def _people(n, t0, p):
    for i in range(n):
        engine.ingest_mail(U, p, "box", str(i), mail_h(f"P{i} <p{i}@example.net>", f"Domanda {i}"), "testo",
                           now=t0 + i)


def test_batch_waits_then_one_call_per_batch(env):
    fake_llm, sent = env
    put(sources={"mail": True}, batch_minutes=60)
    _people(20, at(9), prefs.get(U))
    asyncio.run(engine.stage2(U, prefs.get(U), at(9, 30)))
    assert fake_llm.calls == []
    asyncio.run(engine.stage2(U, prefs.get(U), at(10, 1)))
    assert [c[0] for c in fake_llm.calls] == ["mail", "mail"]          # 15 + 5
    assert store.queued(U, "mail") == []
    assert sent.items == []                                            # nothing important: digest only


def test_budget_defers_and_vip_still_reaches_the_phone(env):
    fake_llm, sent = env
    put(sources={"mail": True}, budget_hour=1, budget_day=1, vip_senders=["vip@example.com"], batch_minutes=60)
    p = prefs.get(U)
    _people(20, at(9), p)
    asyncio.run(engine.stage2(U, p, at(10, 1)))
    assert len(fake_llm.calls) == 1 and len(store.queued(U, "mail")) == 5
    assert "budget" in store.queued(U, "mail")[0]["outcome"]
    engine.ingest_mail(U, p, "box", "v", mail_h("Vip <vip@example.com>", "Serve una firma"), "x", now=at(10, 2))
    asyncio.run(engine.stage2(U, p, at(10, 13)))
    assert len(fake_llm.calls) == 1
    assert sent.items and sent.items[-1]["title"] == "Mail da un mittente importante"


def test_infra_without_budget_still_pushes_plain_alert(env):
    fake_llm, sent = env
    put(budget_hour=0, budget_day=0)
    engine.ingest_infra({"event_type": "down", "job": "backup", "last_output": "exit 2"}, now=at(11))
    asyncio.run(engine.stage2(U, prefs.get(U), at(11, 5)))
    assert fake_llm.calls == [] and len(sent.items) == 1 and "exit 2" in sent.items[0]["body"]
    assert "budget" in store.day_events(U, at(0), at(23))[0]["outcome"]


def test_quiet_hours_only_critical_infra(env):
    fake_llm, sent = env
    put(sources={"mail": True}, infra_critical=["raid"])
    p = prefs.get(U)
    night = at(23, 30)
    _people(2, night - 7200, p)
    engine.ingest_infra({"event_type": "down", "job": "backup"}, now=night)
    engine.ingest_infra({"message": "RAID degradato", "title": "Dischi"}, now=night)
    asyncio.run(engine.stage2(U, p, night + 600))
    assert [c[0] for c in fake_llm.calls] == ["infra"] and len(sent.items) == 1
    waiting = store.queued(U)
    assert len(waiting) == 3 and all(w["due"] == at(7, 30, day=11) for w in waiting)
    asyncio.run(engine.stage2(U, p, at(7, 31, day=11)))
    assert sorted(c[0] for c in fake_llm.calls) == ["infra", "infra", "mail"]


def test_never_while_a_person_is_answered(env):
    fake_llm, sent = env
    put(sources={"mail": True})
    _people(3, at(9), prefs.get(U))
    engine.ingest_infra({"event_type": "down", "job": "x"}, now=at(9))
    llm._STATE["interactive"] = 1
    try:
        asyncio.run(engine.stage2(U, prefs.get(U), at(11)))
    finally:
        llm._STATE["interactive"] = 0
    assert fake_llm.calls == [] and len(store.queued(U)) == 4
    asyncio.run(engine.stage2(U, prefs.get(U), at(11, 2)))
    assert len(fake_llm.calls) == 2


def test_failed_llm_call_counts_and_retries_next_window(env):
    fake_llm, sent = env
    put(sources={"mail": True}, batch_minutes=60)
    _people(2, at(9), prefs.get(U))
    fake_llm.fail = True
    asyncio.run(engine.stage2(U, prefs.get(U), at(10, 1)))
    assert len(fake_llm.calls) == 1 and engine.budget(U, prefs.get(U), at(10, 2))["hour_used"] == 1
    assert len(store.queued(U, "mail")) == 2 and store.due(U, at(10, 30), "mail") == []


# ── actions: mail, documents, calendar ──────────────────────────────────────

def test_important_mail_one_push_and_reply_sent_on_accept(env, client, fake, monkeypatch):
    fake_llm, sent = env
    from assist import himalaya, mailboxes
    fake.add_token("sbmcp_erin", "erin", ["erin", "family"], name="phone")
    put(sources={"mail": True})
    p = prefs.get(U)
    engine.ingest_mail(U, p, "box", "1", mail_h("Ann <ann@example.net>", "Contratto"), "URGENT-TEST firmi?", now=at(9))
    engine.ingest_mail(U, p, "box", "2", mail_h("Ben <ben@example.net>", "Foto"), "URGENT-TEST guarda", now=at(9))
    engine.ingest_mail(U, p, "box", "3", mail_h("Cy <cy@example.net>", "Ciao"), "niente", now=at(9))
    asyncio.run(engine.stage2(U, p, at(11, 1)))
    assert len(fake_llm.calls) == 1 and len(sent.items) == 1 and sent.items[0]["title"] == "2 mail importanti"
    r = client.get("/v1/proactive/events", headers=bearer("sbmcp_erin"), params={"day": "2026-03-10"})
    assert r.status_code == 200, r.text
    evs = {e["title"].split(" — ")[0]: e for e in r.json()["events"]}
    assert evs["Ann"]["action"]["kind"] == "reply" and evs["Ben"]["action"] is None
    assert evs["Cy"]["status"] == "digest"
    assert "snippet" not in json.dumps(r.json())
    box = himalaya.Account(name="box", email="erin@example.com")
    sends = []

    async def for_user(u, **_kw):
        return [box]

    async def send_raw(acc, msg, *, confirmed_by_user=False, autoreply_job=False, authority=None):
        sends.append((acc.name, msg["To"], msg["Subject"], authority is not None and authority.source == "proposal",
                      msg.get_content().strip()))
    monkeypatch.setattr(mailboxes, "for_user", for_user)
    monkeypatch.setattr(himalaya, "send_raw", send_raw)
    eid = evs["Ann"]["id"]
    assert client.post(f"/v1/proactive/events/{eid}/accept", json={}, headers=bearer("sbmcp_erin")).status_code == 422
    r = client.post(f"/v1/proactive/events/{eid}/accept", json={"confirm": True, "draft": "Sì, firmo domani."},
                    headers=bearer("sbmcp_erin"))
    assert r.status_code == 200, r.text
    assert sends == [("box", "ann@example.net", "Re: Contratto", True, "Sì, firmo domani.")]
    assert r.json()["event"]["action"]["state"] == "accepted"
    assert client.post(f"/v1/proactive/events/{eid}/accept", json={"confirm": True},
                       headers=bearer("sbmcp_erin")).status_code == 409


def test_documents_deadline_push_and_reminder(env, client, fake):
    fake_llm, sent = env
    import httpx
    fake.add_token("sbmcp_erin", "erin", ["erin", "family"], name="phone")
    made = []
    fake.routes["GET mem0/v1/calendar/calendars"] = lambda req: httpx.Response(200, json={"calendars": [{"name": "Casa"}]})
    fake.routes["POST mem0/v1/calendar/events"] = lambda req: (made.append(json.loads(req.content)),
                                                               httpx.Response(200, json={"calendar": "Casa"}))[1]
    fake.routes["GET rag/v1/document"] = lambda req: httpx.Response(200, json={"chunks": [{"text": "Importo 42"}]})
    put(sources={"documents": True})
    p = prefs.get(U)
    for i, t in enumerate(["Bolletta luce", "Contratto affitto", "Lettera banca"]):
        engine.ingest_document(U, {"doc_id": f"paperless:{i}", "title": t, "source": "paperless"}, p, now=at(9))
    engine.ingest_document(U, {"doc_id": "paperless:9", "title": "Privato", "tags": ["nobrain"]}, p, now=at(9))
    asyncio.run(engine.stage2(U, p, at(11, 1)))
    assert [c[0] for c in fake_llm.calls] == ["documents"] and len(sent.items) == 1
    assert "20/03/2026" in sent.items[0]["body"] and "Contratto" not in sent.items[0]["body"]
    evs = {e["title"]: e for e in store.day_events(U, at(0), at(23, 59))}
    assert evs["Bolletta luce"]["status"] == "done" and evs["Contratto affitto"]["status"] == "digest"
    assert evs["Privato"]["status"] == "dropped"
    r = client.post(f"/v1/proactive/events/{evs['Bolletta luce']['id']}/accept", json={"confirm": True},
                    headers=bearer("sbmcp_erin"))
    assert r.status_code == 200, r.text
    assert made and made[0]["start"] == "2026-03-20" and made[0]["all_day"] is True
    r = client.post(f"/v1/proactive/events/{evs['Contratto affitto']['id']}/dismiss", headers=bearer("sbmcp_erin"))
    assert r.status_code == 200 and r.json()["event"]["action"]["state"] == "dismissed"


def test_calendar_conflict_soon_pushed_later_digest_no_repeat(env, fake):
    fake_llm, sent = env
    import httpx
    evs = [{"uid": "1", "summary": "Dentista", "start": "2026-03-10T15:00:00+01:00", "end": "2026-03-10T16:00:00+01:00"},
           {"uid": "2", "summary": "Riunione", "start": "2026-03-10T15:30:00+01:00", "end": "2026-03-10T16:30:00+01:00"},
           {"uid": "3", "summary": "Cena", "start": "2026-03-15T20:00:00+01:00", "end": "2026-03-15T22:00:00+01:00"},
           {"uid": "4", "summary": "Cinema", "start": "2026-03-15T21:00:00+01:00", "end": "2026-03-15T23:00:00+01:00"}]
    fake.routes["GET mem0/v1/calendar/events"] = lambda req: httpx.Response(200, json={"events": evs})
    assert asyncio.run(engine.check_calendar(U, at(9))) == 2
    assert len(sent.items) == 1 and "Dentista" in sent.items[0]["body"] and fake_llm.calls == []
    assert asyncio.run(engine.check_calendar(U, at(15))) == 0 and len(sent.items) == 1


# ── sources: baseline, then only new ────────────────────────────────────────

def test_mail_poll_baseline_then_new_only(env, monkeypatch):
    from assist import himalaya, mailboxes
    put(sources={"mail": True})
    box = himalaya.Account(name="box", email="erin@example.com")
    envs = [himalaya.Envelope(id="1", subject="Vecchia", from_addr="a@example.net", date="d1")]
    reads = []

    async def for_user(u, **_kw):
        return [box]

    async def list_envelopes(acc, *, folder="INBOX", query="", page_size=20):
        return list(envs)

    async def read_message(acc, mid, **kw):
        reads.append(mid)
        return himalaya.Message(headers={"from": "Bob <bob@example.net>", "subject": "Nuova",
                                         "message-id": f"<{mid}@x>"}, body="ciao", attachments=[])
    monkeypatch.setattr(mailboxes, "for_user", for_user)
    monkeypatch.setattr(himalaya, "list_envelopes", list_envelopes)
    monkeypatch.setattr(himalaya, "read_message", read_message)
    monkeypatch.setattr(himalaya, "own_addresses", lambda: ["erin@example.com"])
    assert asyncio.run(sources.poll_mail(U, prefs.get(U), at(9))) == 0 and reads == []
    envs.insert(0, himalaya.Envelope(id="2", subject="Nuova", from_addr="bob@example.net", date="d2"))
    assert asyncio.run(sources.poll_mail(U, prefs.get(U), at(9, 15))) == 1 and reads == ["2"]
    assert asyncio.run(sources.poll_mail(U, prefs.get(U), at(9, 30))) == 0 and reads == ["2"]
    assert len(store.queued(U, "mail")) == 1


# ── digest ──────────────────────────────────────────────────────────────────

def test_digest_once_a_day_with_counts(env):
    fake_llm, sent = env
    put(sources={"mail": True}, digest_time="18:30")
    p = prefs.get(U)
    for i in range(5):
        engine.ingest_mail(U, p, "box", f"n{i}", mail_h("news@shop.example", f"N{i}", list_unsubscribe="<x>"), "",
                           now=at(9))
    engine.ingest_mail(U, p, "box", "g", mail_h("noreply@forge.example", "Run failed"), "", now=at(9))
    asyncio.run(engine.tick_user(U, at(18)))
    assert sent.items == []
    asyncio.run(engine.tick_user(U, at(18, 31)))
    assert len(sent.items) == 1 and sent.items[0]["title"] == "Cosa ha fatto ERI oggi"
    body = sent.items[0]["body"]
    assert "5 newsletter o lista" in body and "Run failed" in body and "0 volte" in body
    asyncio.run(engine.tick_user(U, at(19)))
    assert len(sent.items) == 1


def test_day_budget_gone_moves_waiting_mail_to_digest(env):
    fake_llm, sent = env
    put(sources={"mail": True}, budget_hour=1, budget_day=1)
    p = prefs.get(U)
    _people(17, at(16), p)
    asyncio.run(engine.stage2(U, p, at(18, 1)))
    assert len(store.queued(U, "mail")) == 2
    asyncio.run(engine.tick_user(U, at(18, 31)))
    assert store.queued(U, "mail") == [] and "Domanda 16" in sent.items[-1]["body"]


# ── settings API ────────────────────────────────────────────────────────────

def test_prefs_api_defaults_validation_and_owner_only_infra(env, client, fake, monkeypatch):
    monkeypatch.setattr(engine, "infra_user", lambda: "erin")
    fake.add_token("sbmcp_erin", "erin", ["erin", "family"], name="phone")
    fake.add_token("sbmcp_cleo", "cleo", ["cleo", "family"], name="phone2")
    r = client.get("/v1/proactive/prefs", headers=bearer("sbmcp_erin"))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["sources"] == {"infra": True, "mail": False, "documents": False, "calendar": False,
                                 "messages": False}
    assert d["budget_hour"] == 4 and d["budget_day"] == 12 and d["infra_owner"] is True
    r = client.put("/v1/proactive/prefs", json={"budget_hour": 99}, headers=bearer("sbmcp_erin"))
    assert r.status_code == 422
    r = client.put("/v1/proactive/prefs", json={"budget_hour": 6, "budget_day": 3}, headers=bearer("sbmcp_erin"))
    assert r.status_code == 422
    r = client.put("/v1/proactive/prefs", json={"sources": {"mail": True}, "vip_senders": "A@Example.com\n@family.example",
                                                "quiet_start": "23:00"}, headers=bearer("sbmcp_erin"))
    assert r.status_code == 200 and r.json()["sources"]["mail"] is True
    assert r.json()["vip_senders"] == ["a@example.com", "@family.example"] and r.json()["quiet_start"] == "23:00"
    r = client.put("/v1/proactive/prefs", json={"sources": {"infra": False, "mail": True}, "infra_agent": "X"},
                   headers=bearer("sbmcp_cleo"))
    assert r.status_code == 200 and r.json()["infra_owner"] is False and r.json()["infra_agent"] == ""
    assert prefs.get("cleo")["sources"]["infra"] is True        # not the owner: ignored
    r = client.get("/v1/proactive/stats", headers=bearer("sbmcp_erin"))
    assert r.status_code == 200 and r.json()["budget"]["day_max"] == 12


# ── the webhook ─────────────────────────────────────────────────────────────

def _infra(payload):
    body = json.dumps(payload).encode()
    sig = hmac.new(INFRA.encode(), body, hashlib.sha256).hexdigest()
    return body, {"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig}"}


def test_webhook_queues_instead_of_pushing_when_active(env, client, monkeypatch):
    fake_llm, sent = env
    monkeypatch.setenv("PUSH_ROUTE_SECRET_INFRA", INFRA)
    internal.reset_state()
    monkeypatch.setattr(engine, "infra_user", lambda: "erin")
    monkeypatch.setattr(engine, "_ops_ready", lambda: True)
    body, h = _infra({"event_type": "down", "job": "nightly"})
    r = client.post("/v1/internal/push/infra", content=body, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "queued" and r.json()["proactive"] is True
    body, h = _infra({"event_type": "up", "job": "nightly"})
    assert client.post("/v1/internal/push/infra", content=body, headers=h).json()["status"] == "resolved"
    assert sent.items == []
    # infra source off → the old plain push path (returns delivered/error, not queued)
    put(sources={"infra": False})
    body, h = _infra({"event_type": "down", "job": "other"})
    r = client.post("/v1/internal/push/infra", content=body, headers=h)
    assert r.json().get("proactive") is None and len(sent.items) == 1


def test_job_runs_a_tick(env, monkeypatch):
    monkeypatch.setattr(engine, "infra_user", lambda: "erin")
    from assist import jobs
    assert "proactive" in jobs.JOBS
    out = asyncio.run(jobs.JOBS["proactive"]({}))
    assert out["status"] == "ok" and out["users"][0]["user"] == "erin"


# ── the noise of a realistic day (SPEC §164.6) ──────────────────────────────

# a realistic mail body: ~800 characters, of which the first 600 reach the model
BODY = ("Buongiorno, le scrivo in merito alla questione di cui abbiamo parlato la settimana scorsa. " * 9)[:800]


def simulate_day(monkeypatch, overrides=None):
    """150 mails, 30 alerts, 10 documents over one day, with the defaults
    (plus mail and documents turned on). Returns the counters."""
    put(sources={"mail": True, "documents": True}, vip_senders=["vip@example.com"],
        deny_senders=["@spammy.example"], **(overrides or {}))
    p = prefs.get(U)
    import random
    rnd = random.Random(7)
    arrivals = []

    def when():
        return at(7) + rnd.random() * 16 * 3600        # 07:00–23:00

    for i in range(45):
        arrivals.append((when(), "mail", mail_h(f"news{i % 9}@letters.example", f"Newsletter {i}",
                                                list_unsubscribe="<mailto:u@letters.example>")))
    for i in range(25):
        arrivals.append((when(), "mail", mail_h(f"shop{i % 5}@shop.example", f"Offerta: {10 + i}% di sconto")))
    for i in range(30):
        arrivals.append((when(), "mail", mail_h(f"noreply@svc{i % 6}.example", f"Notifica {i}")))
    for i in range(10):
        arrivals.append((when(), "mail", mail_h(f"x{i}@junk.example", f"Vinci {i}", x_spam_flag="YES")))
    for i in range(5):
        arrivals.append((when(), "mail", mail_h(f"a{i}@spammy.example", f"Ciao {i}")))
    for i in range(3):
        arrivals.append((when(), "mail", mail_h("Vip <vip@example.com>", f"Richiesta {i}?")))
    for t in range(12):                                   # 32 mails from people in 12 threads
        root = f"<thread{t}@example.net>"
        base = when()
        for k in range(3 if t < 8 else 2):
            arrivals.append((base + k * rnd.random() * 3 * 3600, "mail",
                             mail_h(f"Person{t} <p{t}@example.net>", ("Re: " if k else "") + f"Argomento {t}",
                                    mid=f"<t{t}m{k}@example.net>" if k else root, refs=root if k else "")))
    alerts = []
    for k in range(6):                                    # a flapping check: down/up in 2 minutes, 6 times
        t0 = at(8) + k * 7200
        alerts += [(t0, {"event_type": "down", "job": "backup-nightly"}), (t0 + 120, {"event_type": "up", "job": "backup-nightly"})]
    for k in range(4):                                    # a disk check failing four times in the afternoon
        alerts.append((at(13) + k * 1800, {"event_type": "down", "job": "disk-check", "last_output": "92% used"}))
    for k in range(10):
        alerts.append((when(), {"name": "diun", "status": "new", "source": "diun", "output": f"image{k}:1.{k}"}))
    alerts += [(at(10, 15), {"name": "graph-update", "status": "failed", "source": "cron", "output": "exit 1"}),
               (at(10, 45), {"name": "graph-update", "status": "failed", "source": "cron", "output": "exit 1"}),
               (at(16), {"message": "litellm non risponde", "title": "Servizio giù"}),
               (at(21), {"message": "Temperatura CPU alta", "title": "Sensori"})]
    docs = [(at(9) + k * 1200, {"doc_id": f"paperless:{k}", "title": t, "source": "paperless"})
            for k, t in enumerate(["Bolletta gas", "Lettera", "Estratto conto", "Contratto palestra", "Ricevuta",
                                   "Bolletta acqua", "Lettera comune", "Referto", "Garanzia", "Multa"])]
    assert len([a for a in arrivals if a[1] == "mail"]) == 150 and len(alerts) == 30 and len(docs) == 10
    timeline = sorted([(t, "mail", h) for t, _, h in arrivals] + [(t, "infra", a) for t, a in alerts]
                      + [(t, "doc", d) for t, d in docs], key=lambda x: x[0])
    monkeypatch.setattr(sources, "poll_mail", lambda *a, **k: asyncio.sleep(0, 0))
    monkeypatch.setattr(sources, "poll_documents", lambda *a, **k: asyncio.sleep(0, 0))
    i = 0
    t = at(7)
    end = at(7, 45, day=11)
    n = 0
    while t <= end:                                       # one tick a minute, as the worker
        while i < len(timeline) and timeline[i][0] <= t:
            _, kind, item = timeline[i]
            n += 1
            if kind == "mail":
                engine.ingest_mail(U, p, "box", str(n), item, ("URGENT-TEST? " if "Vip" in item["from"] else "") + BODY,
                                   ("erin@example.com",), now=timeline[i][0])
            elif kind == "infra":
                engine.ingest_infra(item, now=timeline[i][0])
            else:
                engine.ingest_document(U, item, p, now=timeline[i][0])
            i += 1
        asyncio.run(engine.tick_user(U, t))
        t += 60
    rows = store.calls_between(U, at(0), end + 1)
    return {"calls": len(rows), "by_purpose": {k: sum(1 for r in rows if r["purpose"] == k) for k in
                                               ("mail", "documents", "infra")},
            "gpu_s": engine.gpu_seconds(rows), "pushes": None, "events": len(store.day_events(U, at(0), end + 1))}


def test_simulated_day_noise(env, monkeypatch, capsys):
    fake_llm, sent = env
    out = simulate_day(monkeypatch)
    out["pushes"] = len(sent.items)
    with capsys.disabled():
        print(f"\n[§164.6] simulated day (150 mails, 30 alerts, 10 documents, defaults): {out}")
    # a handful of calls for mail, not one per mail
    assert out["by_purpose"]["mail"] <= 8
    assert out["by_purpose"]["infra"] <= 4                 # flaps resolve themselves, repeats are counted
    assert out["by_purpose"]["documents"] <= 3
    day1 = [r for r in store.calls_between(U, at(0), at(0, day=11))]
    assert len(day1) <= prefs.DEFAULTS["budget_day"]
    assert out["pushes"] <= 10


def test_a_crashing_action_is_not_retried_every_tick(env, monkeypatch):
    fake_llm, sent = env
    put()

    async def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(engine, "act_infra", boom)
    engine.ingest_infra({"event_type": "down", "job": "x"}, now=at(9))
    asyncio.run(engine.stage2(U, prefs.get(U), at(9, 5)))
    asyncio.run(engine.stage2(U, prefs.get(U), at(9, 6)))
    assert len(sent.items) == 1 and store.queued(U) == []


def test_infra_push_priority_is_info_unless_critical(env):
    """A normal failed job must not raise the phone's heads-up "alarms" channel."""
    fake_llm, sent = env
    put(budget_hour=0, budget_day=0, infra_critical=["raid"])
    engine.ingest_infra({"event_type": "down", "job": "backup", "last_output": "exit 2"}, now=at(11))
    engine.ingest_infra({"event_type": "down", "job": "disk", "last_output": "RAID degradato"}, now=at(11))
    asyncio.run(engine.stage2(U, prefs.get(U), at(11, 5)))
    by = {("RAID" in it["body"]): it["priority_hint"] for it in sent.items}
    assert by.get(False) == "info" and by.get(True) == "critical", sent.items
