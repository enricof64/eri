# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Agenda (SPEC §35): brief preferences, the phone's short-lived calendar
upload, the brief's composition and conversation, the agenda tools."""
import asyncio
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from conftest import bearer

from assist import jobs, notify, push
from assist.agenda import brief, phone, prefs, slots
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext

TZ = ZoneInfo("Europe/Paris")
H = {"Authorization": "Bearer int-tok"}


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("JOBS_STATE", str(tmp_path / "jobs.json"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    monkeypatch.delenv("BRIEFING_USERS", raising=False)
    push.reset()
    phone.reset()
    from assist.agenda import routes
    routes._LAST_SEND.clear()
    yield
    push.reset()
    phone.reset()


def _tok(fake, user="erin"):
    fake.add_token(f"sbmcp_{user}", user, [user], name=f"app-{user}")
    return bearer(f"sbmcp_{user}")


def _ntfy(fake, tmp_path, user="erin", topic="upErin1"):
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": user, "device_id": f"d-{user}", "instance": "",
         "endpoint": f"https://ntfy.example.com/{topic}?up=1", "updated": 1, "created": 1}]}))
    seen = []
    fake.routes[f"POST ntfy.example.com/{topic}"] = lambda req: (seen.append(json.loads(req.content)),
                                                             httpx.Response(200))[1]
    return seen


TODAY = {"date": "2026-10-13", "user_id": "erin",
         "events": [{"start": "2026-10-13T07:30:00Z", "summary": "Dentista", "location": "Springfield"}],
         "tasks": {"overdue": [{"title": "Pagare bollo", "due_date": "2026-10-01"}],
                   "due_soon": [], "open_count": 4, "top": []},
         "birthdays": [{"name": "Marie"}], "reminders": [], "journal": None}


def _today(fake):
    fake.routes["GET mem0/v1/today"] = lambda req: httpx.Response(200, json=TODAY)


def _at(monkeypatch, y, mo, d, hh, mm):
    monkeypatch.setattr(jobs, "_now", lambda: datetime(y, mo, d, hh, mm, tzinfo=TZ))


WORK = [{"title": "Riunione progetto", "start": "2026-10-13T10:00:00+02:00",
         "end": "2026-10-13T11:00:00+02:00", "location": "Sala 2", "calendar": "Lavoro",
         "description": "SEGRETO: ordine del giorno", "attendees": ["boss@corp"]},
        {"title": "Domani", "start": "2026-10-14T09:00:00+02:00", "calendar": "Lavoro"}]


# ── preferences ─────────────────────────────────────────────────────────────

def test_prefs_defaults_and_update(client, fake):
    h = _tok(fake)
    r = client.get("/v1/agenda/prefs", headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["days"] == [0, 1, 2, 3, 4, 5, 6] and d["sections"] == list(prefs.SECTIONS)
    assert d["phone_calendar"] is False and d["phone"] == {"present": False}
    r = client.put("/v1/agenda/prefs", headers=h, json={
        "enabled": True, "time": "07:15", "days": "weekdays", "sections": ["mail", "events"],
        "phone_calendar": True})
    d = r.json()
    assert r.status_code == 200, r.text
    assert d["enabled"] is True and d["time"] == "07:15" and d["days"] == [0, 1, 2, 3, 4]
    assert d["sections"] == ["events", "mail"] and d["phone_calendar"] is True
    # the same briefing time/opt-in the job and /v1/app/notify/prefs use
    assert notify.user_prefs("erin")["briefing_time"] == "07:15"
    for bad in ({"time": "05:00"}, {"days": [7]}, {"days": "never"}, {"sections": ["horoscope"]}):
        assert client.put("/v1/agenda/prefs", headers=h, json=bad).status_code == 422, bad


def test_work_in_brief_is_opt_in(client, fake):
    """SPEC §56, owner decision 1: work information in the personal brief is a
    per-person setting, off by default."""
    h = _tok(fake)
    assert client.get("/v1/agenda/prefs", headers=h).json()["work_in_brief"] is False
    d = client.put("/v1/agenda/prefs", headers=h, json={"work_in_brief": True}).json()
    assert d["work_in_brief"] is True and d["phone_calendar"] is False
    # other changes keep it
    d = client.put("/v1/agenda/prefs", headers=h, json={"days": "weekdays"}).json()
    assert d["work_in_brief"] is True
    assert prefs.get("cleo")["work_in_brief"] is False


def test_service_token_and_anonymous_refused(client, fake):
    fake.add_token("sbmcp_all", "all", ["all"], name="svc")
    assert client.get("/v1/agenda/prefs", headers=bearer("sbmcp_all")).status_code == 403
    assert client.post("/v1/agenda/phone-events", json={"events": []}).status_code == 401


# ── phone calendar upload ───────────────────────────────────────────────────

def test_phone_events_need_opt_in_and_are_whitelisted(client, fake):
    h = _tok(fake)
    r = client.post("/v1/agenda/phone-events", headers=h, json={"events": WORK})
    assert r.status_code == 409          # «phone calendar» off: nothing stored
    assert phone.status("erin") == {"present": False}
    client.put("/v1/agenda/prefs", headers=h, json={"phone_calendar": True})
    r = client.post("/v1/agenda/phone-events", headers=h,
                    json={"events": WORK + [{"title": "no start"}], "calendars": ["Lavoro"]})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["present"] and d["count"] == 2 and d["calendars"] == ["Lavoro"]
    # status never returns the events themselves
    st = client.get("/v1/agenda/phone-events", headers=h).json()
    assert "events" not in st and st["count"] == 2
    held = phone._CACHE["erin"]["events"]
    assert all(set(e) <= {"title", "start", "end", "all_day", "location", "calendar"} for e in held)
    assert "SEGRETO" not in json.dumps(held) and "boss@corp" not in json.dumps(held)
    # another user sees nothing of it
    assert client.get("/v1/agenda/phone-events", headers=_tok(fake, "cleo")).json() == {"present": False}
    assert client.delete("/v1/agenda/phone-events", headers=h).json() == {"forgotten": True}
    assert phone.status("erin") == {"present": False}


def test_phone_ttl_and_consume():
    phone.put("erin", WORK, ttl=600, now=1000.0)
    assert phone.status("erin", now=1500.0)["present"]
    assert phone.status("erin", now=1601.0) == {"present": False}       # expired, purged
    phone.put("erin", WORK, ttl=10 ** 9, now=1000.0)
    assert phone._CACHE["erin"]["expires_at"] == 1000.0 + phone.ttl_s()  # capped
    evs = phone.events_for("erin", date(2026, 10, 13), TZ, consume=False, now=1001.0)
    assert [e["title"] for e in evs] == ["Riunione progetto"]               # only that day
    assert phone.events_for("erin", date(2026, 10, 13), TZ, consume=True, now=1001.0)
    assert phone.events_for("erin", date(2026, 10, 13), TZ, consume=True, now=1001.0) is None


def test_turning_phone_calendar_off_forgets(client, fake):
    h = _tok(fake)
    client.put("/v1/agenda/prefs", headers=h, json={"phone_calendar": True})
    client.post("/v1/agenda/phone-events", headers=h, json={"events": WORK})
    client.put("/v1/agenda/prefs", headers=h, json={"phone_calendar": False})
    assert phone.status("erin") == {"present": False}


# ── composition ─────────────────────────────────────────────────────────────

MENU = ("[ERI Chef · menu]\nmartedì 2026-10-13:\n  - [41] pranzo: Insalata\n"
        "  - [42] cena: Risotto ai funghi (slug: risotto-ai-funghi) — con parmigiano")
SPESA = "[ERI Chef · lista_spesa]\nLista «Spesa»: 5 da prendere, 2 spuntate.\n- [ab] latte"


def test_parsers():
    assert brief.parse_dinner(MENU) == "Risotto ai funghi (con parmigiano)"
    assert brief.parse_dinner("Menu vuoto dal 2026-10-13 al 2026-10-13.") == ""
    assert brief.parse_shopping(SPESA) == 5
    assert brief.parse_shopping("Nessuna lista della spesa in Mealie") == 0
    assert brief.parse_shopping("boh") is None


def _chef(monkeypatch, menu=MENU, spesa=SPESA):
    async def tool(p, op, args):
        assert p.user_id == "erin"          # the caller's own connector
        text = {"menu": menu, "lista_spesa": spesa}[op]
        return None if text is None else "\n".join(text.splitlines()[1:])
    monkeypatch.setattr(brief, "_chef_tool", tool)


def test_full_brief_with_every_section(client, fake, tmp_path, monkeypatch):
    seen = _ntfy(fake, tmp_path)
    _today(fake)
    _chef(monkeypatch)

    async def mail(p, day):
        return {"count": 2, "subjects": ["Mario — «Contratto»", "Banca — «Bonifico»"]}
    monkeypatch.setattr(brief, "_mail", mail)
    asyncio.run(prefs.put("erin", phone_calendar=True))
    phone.put("erin", WORK)
    _at(monkeypatch, 2026, 10, 13, 8, 45)
    fake.llm_reply("09:30 Dentista\n10:00 Riunione progetto\nCena: risotto")
    r = client.post("/v1/internal/jobs/briefing", headers=H)
    assert r.status_code == 200, r.text
    u = r.json()["users"]["erin"]
    assert u["delivered"] and u["conversation_id"]
    # the facts given to the model include the phone's work events and the extras
    facts = fake.llm_requests[-1]["messages"][1]["content"]
    assert "10:00–11:00 Riunione progetto @ Sala 2" in facts and "SEGRETO" not in facts
    assert "Risotto ai funghi" in facts and "Contratto" in facts
    # short push, opening the conversation
    assert seen[0]["body"].startswith("09:30 Dentista")
    assert seen[0]["deep_link"] == f"brain://chat/{u['conversation_id']}"
    # the full brief is in the «ERI Agenda» conversation
    from assist.history import service as history
    st = history.store()
    conv = st.get_conversation(u["conversation_id"])
    assert conv["title"] == "ERI Agenda" and conv["owner"] == "erin" and conv["category"] == "chat"
    msgs = st.all_messages(conv["id"])
    full = msgs[-1]["content"]
    for bit in ("Dentista", "Riunione progetto", "Pagare bollo", "Marie", "Risotto ai funghi",
                "5 cose da prendere", "Posta importante** (2)"):
        assert bit in full, bit
    # the phone's events were used once and dropped
    assert phone.status("erin") == {"present": False}
    assert prefs.get("erin")["conversation_id"] == conv["id"]


def test_second_brief_same_conversation_bound_to_agent(client, fake, tmp_path, monkeypatch):
    from assist.agents import service as agents
    agents.store()._rows("DELETE FROM agents")
    _ntfy(fake, tmp_path)
    _today(fake)
    _at(monkeypatch, 2026, 10, 13, 9, 0)
    r1 = client.post("/v1/internal/jobs/briefing", headers=H, json={"mode": "now"}).json()
    # the agent is registered after the first brief: the conversation gets bound to it
    a = agents.store().create("erin", {"name": "ERI Agenda", "visibility": "everyone", "tools": None})
    r2 = client.post("/v1/internal/jobs/briefing", headers=H, json={"mode": "now"}).json()
    c1, c2 = r1["users"]["erin"]["conversation_id"], r2["users"]["erin"]["conversation_id"]
    assert c1 == c2
    from assist.history import service as history
    conv = history.store().get_conversation(c1)
    assert conv["meta"]["agent_id"] == a["id"]


def test_sections_and_missing_sources(client, fake, monkeypatch):
    _today(fake)
    _chef(monkeypatch, menu=None, spesa=None)          # no Mealie connector
    asyncio.run(prefs.put("erin", sections=["events", "work", "dinner"], phone_calendar=True))
    _at(monkeypatch, 2026, 10, 13, 9, 0)
    fake.llm_reply("ok")
    r = client.post("/v1/internal/jobs/briefing", headers=H, json={"dry_run": True})
    u = r.json()["users"]["erin"]
    f = u["facts"]
    assert "agenda" in f and "task_scaduti" not in f and "meteo" not in f and "compleanni_oggi" not in f
    assert "cena_stasera" not in f                     # no connector: section left out
    assert f["agenda_lavoro"] is None                   # wanted, but the phone sent nothing
    assert "Non ricevuto dal telefono" in u["full"]
    assert "Pagare bollo" not in u["full"]


def test_days_filter_and_dry_run_keeps_phone_events(client, fake, monkeypatch):
    _today(fake)
    asyncio.run(prefs.put("erin", days="weekdays", phone_calendar=True))
    phone.put("erin", [{**WORK[0], "start": "2026-10-17T10:00:00+02:00",
                          "end": "2026-10-17T11:00:00+02:00"}])
    _at(monkeypatch, 2026, 10, 17, 9, 0)               # Saturday
    r = client.post("/v1/internal/jobs/briefing", headers=H)
    assert r.json()["users"]["erin"]["skipped"] == "not on sabato"
    # a preview (POST /v1/agenda/brief) consumes nothing
    r = client.post("/v1/agenda/brief", headers=_tok(fake), json={})
    assert r.status_code == 200, r.text
    assert "Riunione progetto" in r.json()["full"] and phone.status("erin")["present"]


def test_send_now_is_rate_limited(client, fake, tmp_path, monkeypatch):
    _ntfy(fake, tmp_path)
    _today(fake)
    _at(monkeypatch, 2026, 10, 13, 9, 0)
    h = _tok(fake)
    r = client.post("/v1/agenda/brief", headers=h, json={"send": True})
    assert r.status_code == 200 and r.json()["delivered"], r.text
    assert client.post("/v1/agenda/brief", headers=h, json={"send": True}).status_code == 429


# ── slots and tools ─────────────────────────────────────────────────────────

def test_free_slots_pure():
    day = date(2026, 10, 13)
    busy = slots.busy_of([
        {"start": "2026-10-13T09:00:00+02:00", "end": "2026-10-13T10:00:00+02:00"},
        {"start": "2026-10-13T09:30:00+02:00", "end": "2026-10-13T11:15:00+02:00"},   # overlaps
        {"start": "2026-10-13", "all_day": True},                                       # ignored
        {"start": "2026-10-13T16:00:00Z", "end": "2026-10-13T17:00:00Z"}], TZ)          # 18-19 local
    free = slots.free_slots(day, busy, TZ, slots.parse_hhmm("08:00", None), slots.parse_hhmm("19:00", None), 30)
    assert [slots.fmt_slot(a, b) for a, b in free] == ["08:00–09:00 (1 h 00)", "11:15–18:00 (6 h 45)"]
    late = datetime(2026, 10, 13, 17, 41, tzinfo=TZ)
    free = slots.free_slots(day, busy, TZ, slots.parse_hhmm("08:00", None), slots.parse_hhmm("19:00", None),
                            15, not_before=late)
    # «now» 17:41 rounds up to 17:45; then busy from 18:00
    assert [slots.fmt_slot(a, b) for a, b in free] == ["17:45–18:00 (15 min)"]


def _ctx(user="erin", text="", turn="t1"):
    return ToolContext(principal=Principal(user_id=user, scopes=(user,), token_name="t",
                                           declared_scope=user),
                       user_text=text, turn_id=turn)


def _events(fake, evs):
    def h(req):
        assert req.url.params["user_id"] == "erin"
        return httpx.Response(200, json={"events": evs})
    fake.routes["GET mem0/v1/calendar/events"] = h


def test_calendar_free_with_phone_busy(fake):
    _events(fake, [{"uid": "u1", "summary": "Dentista", "start": "2030-10-22T09:00:00+02:00",
                    "end": "2030-10-22T10:00:00+02:00"}])
    out = asyncio.run(REGISTRY["calendar_free"].handler(_ctx(), {
        "start": "2030-10-22", "min_minutes": 60, "day_start": "08:00", "day_end": "13:00",
        "busy": [{"start": "2030-10-22T10:30:00+02:00", "end": "2030-10-22T12:00:00+02:00"}]}))
    assert "12:00–13:00 (1 h 00)" in out and "08:00–09:00 (1 h 00)" in out
    assert "10:00–10:30" not in out and "is NOT included" not in out


def test_calendar_add_needs_a_later_explicit_yes(fake):
    fake.routes["GET mem0/v1/calendar/calendars"] = lambda req: httpx.Response(
        200, json={"calendars": [{"name": "Personale", "url": "x", "owner": "erin"}]})
    posted = []
    fake.routes["POST mem0/v1/calendar/events"] = lambda req: (
        posted.append(json.loads(req.content)),
        httpx.Response(200, json={"uid": "n1", "calendar": "Personale"}))[1]
    add = REGISTRY["calendar_add"].handler
    ctx = _ctx(text="fissa palestra domani alle 18", turn="t1")
    out = asyncio.run(add(ctx, {"summary": "Palestra", "start": "2026-10-14T18:00"}))
    assert "DRAFT" in out and ctx.confirm and posted == []
    cid = ctx.confirm["id"]
    # the model cannot confirm in the same turn, nor without a «sì»
    assert "Do not confirm" in asyncio.run(add(_ctx(text="sì", turn="t1"), {"confirm_id": cid}))
    assert "not an explicit confirmation" in asyncio.run(add(_ctx(text="aspetta", turn="t2"), {"confirm_id": cid}))
    assert "expired" in asyncio.run(add(_ctx("cleo", "sì", "t2"), {"confirm_id": cid}))
    out = asyncio.run(add(_ctx(text="sì", turn="t2"), {"confirm_id": cid}))
    assert out.startswith("Created") and posted == [{"summary": "Palestra", "start": "2026-10-14T18:00",
                                                    "all_day": False, "user_id": "erin"}]
    assert "expired" in asyncio.run(add(_ctx(text="sì", turn="t3"), {"confirm_id": cid}))   # used once


def test_calendar_add_without_a_calendar_makes_no_draft(fake):
    """#377: fresh install, no CalDAV: no draft and no «lo confermi?»."""
    from assist.tools import close_report, open_report
    fake.routes["GET mem0/v1/calendar/calendars"] = lambda req: httpx.Response(
        503, json={"detail": "Nextcloud CalDAV is not configured"})
    ctx = _ctx(text="ricordami domani alle 9 di chiamare il dentista", turn="t1")
    rep, token = open_report()
    try:
        out = asyncio.run(REGISTRY["calendar_add"].handler(
            ctx, {"summary": "Chiamare il dentista", "start": "2026-10-22T09:00"}))
    finally:
        close_report(token)
    assert "No calendar is linked" in out and "DRAFT" not in out
    assert ctx.confirm is None and rep.get("err") == "calendar.not_linked"


def test_calendar_move_keeps_duration(fake):
    _events(fake, [{"uid": "u-9", "summary": "Call con Mario", "start": "2026-10-13T15:00:00+02:00",
                    "end": "2026-10-13T15:45:00+02:00"}])
    patched = []
    fake.routes["PATCH mem0/v1/calendar/events/u-9"] = lambda req: (
        patched.append(json.loads(req.content)), httpx.Response(200, json={}))[1]
    mv = REGISTRY["calendar_move"].handler
    ctx = _ctx(text="sposta la call con mario alle 17", turn="t1")
    out = asyncio.run(mv(ctx, {"title": "mario", "date": "2026-10-13", "start": "2026-10-13T17:00"}))
    assert "DRAFT" in out and "15:00–15:45" in out and "17:00–17:45" in out, out
    out = asyncio.run(mv(_ctx(text="sì grazie", turn="t2"), {"confirm_id": ctx.confirm["id"]}))
    assert out.startswith("Done") and patched == [{"start": "2026-10-13T17:00", "end": "2026-10-13T17:45",
                                                    "user_id": "erin"}]
    assert "No event" in asyncio.run(mv(_ctx(), {"title": "Luigi", "date": "2026-10-13",
                                                     "start": "2026-10-13T17:00"}))


def test_task_update_keeps_title(fake, mem_tasks):
    store = mem_tasks([{"id": 7, "title": "Pagare bollo"}])
    ref = store.task("Pagare bollo").ref
    out = asyncio.run(REGISTRY["task_update"].handler(_ctx(), {"id": ref, "done": True}))
    t = store.task("Pagare bollo")
    assert "Pagare bollo" in out and t.done and t.completed_at


# ── «Oggi» widget: tonight’s dinner ─────────────────────────────────────────

def test_tonight_dinner_for_the_widget(client, fake, monkeypatch):
    h = _tok(fake)
    _chef(monkeypatch)
    _at(monkeypatch, 2026, 10, 13, 17, 0)
    r = client.get("/v1/agenda/tonight", headers=h)
    assert r.status_code == 200, r.text
    assert r.json() == {"date": "2026-10-13", "dinner": "Risotto ai funghi (con parmigiano)"}


def test_tonight_without_chef_or_with_empty_menu(client, fake, monkeypatch):
    h = _tok(fake)
    _at(monkeypatch, 2026, 10, 13, 17, 0)
    _chef(monkeypatch, menu=None)
    assert client.get("/v1/agenda/tonight", headers=h).json()["dinner"] is None
    _chef(monkeypatch, menu="[ERI Chef · menu]\\nMenu vuoto dal 2026-10-13 al 2026-10-13.")
    assert client.get("/v1/agenda/tonight", headers=h).json()["dinner"] == ""


def test_tonight_is_person_only(client, fake):
    fake.add_token("sbmcp_all", "all", ["all"], name="svc")
    assert client.get("/v1/agenda/tonight").status_code == 401
    assert client.get("/v1/agenda/tonight", headers=bearer("sbmcp_all")).status_code == 403
