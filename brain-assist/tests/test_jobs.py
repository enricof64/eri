# SPDX-License-Identifier: MPL-2.0
"""P9: job lanciati dal cron dell'host (compleanni, briefing)."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from assist import internal, jobs, notify, push

EP = "https://ntfy.example.com/upErin1?up=1"
H = {"Authorization": "Bearer int-tok"}


@pytest.fixture(autouse=True)
def _p9(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("JOBS_STATE", str(tmp_path / "jobs.json"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    monkeypatch.delenv("BRIEFING_USERS", raising=False)
    monkeypatch.delenv("BRIEFING_TIME", raising=False)
    push.reset()
    notify.reset_stats()
    internal.reset_state()
    yield
    push.reset()


def _register(tmp_path, user="erin", topic="upErin1"):
    p = tmp_path / "push.json"
    regs = json.loads(p.read_text())["registrations"] if p.exists() else []
    regs.append({"user_id": user, "device_id": f"d-{user}", "instance": "",
                 "endpoint": f"https://ntfy.example.com/{topic}?up=1", "updated": 1, "created": 1})
    p.write_text(json.dumps({"version": 1, "registrations": regs}))


def _ntfy(fake, topic="upErin1"):
    seen = []
    fake.routes[f"POST ntfy.example.com/{topic}"] = lambda req: (seen.append(req), httpx.Response(200))[1]
    return seen


def _birthdays(fake, people):
    def h(req):
        assert req.url.params["user_id"] == "erin"
        return httpx.Response(200, json={"date": "2026-10-06", "count": len(people), "birthdays": people})
    fake.routes["GET mem0/v1/crm/birthdays-today"] = h


# ── compleanni ──────────────────────────────────────────────────────────────

def test_compleanni_silent_when_none(client, fake, tmp_path):
    _register(tmp_path)
    seen = _ntfy(fake)
    _birthdays(fake, [])
    r = client.post("/v1/internal/jobs/compleanni", headers=H)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "ok" and d["delivered"] == 0 and d["users"]["erin"]["count"] == 0
    assert seen == [] and fake.llm_requests == []      # niente LLM, niente notifica


def test_compleanni_syncs_the_calendar_events_first_and_survives_a_failed_sync(client, fake, tmp_path):
    _register(tmp_path)
    _ntfy(fake)
    _birthdays(fake, [])
    calls = []
    fake.routes["POST mem0/v1/crm/birthday-events/sync"] = lambda req: (calls.append(req.url.params["user_id"]), httpx.Response(200, json={"status": "disabled"}))[1]
    d = client.post("/v1/internal/jobs/compleanni", headers=H).json()
    assert calls == ["erin"] and d["calendar"] == {"erin": "disabled"} and d["status"] == "ok"
    fake.routes["POST mem0/v1/crm/birthday-events/sync"] = lambda req: httpx.Response(503, json={"detail": "x"})
    d = client.post("/v1/internal/jobs/compleanni", headers=H).json()
    assert d["status"] == "ok" and d["calendar"]["erin"].startswith("error")
    calls.clear()
    fake.routes["POST mem0/v1/crm/birthday-events/sync"] = lambda req: calls.append(1) or httpx.Response(200, json={})
    client.post("/v1/internal/jobs/compleanni", headers=H, json={"dry_run": True})
    assert calls == []                                             # a dry run writes nothing


def test_compleanni_one_llm_call_no_tools(client, fake, tmp_path):
    _register(tmp_path)
    seen = _ntfy(fake)
    _birthdays(fake, [{"id": 7, "name": "Marie Dupont", "first_name": "Marie", "age": 40,
                       "description": "amie de Paris"}])
    fake.routes["GET mem0/v1/crm/contacts/7"] = lambda req: httpx.Response(
        200, json={"contact": {"complete_name": "Marie Dupont", "description": "amie de Paris"}})
    fake.llm_reply("Oggi compie gli anni Marie Dupont (40 anni)\n«Joyeux anniversaire Marie !»")
    r = client.post("/v1/internal/jobs/compleanni", headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["delivered"] == 1
    assert len(fake.llm_requests) == 1 and "tools" not in fake.llm_requests[0]
    sent = json.loads(seen[0].content)
    assert sent["type"] == "reminder" and "Joyeux" in sent["body"] and "Marie" in sent["title"]


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_compleanni_llm_down_still_notifies(client, fake, tmp_path):
    _register(tmp_path)
    seen = _ntfy(fake)
    _birthdays(fake, [{"id": 7, "name": "Luca", "age": None}])
    orig = fake.handler

    def broken(req):
        if req.url.host == "llm":
            return httpx.Response(500, text="boom")
        return orig(req)
    from assist import http
    http.reset(httpx.MockTransport(broken))
    r = client.post("/v1/internal/jobs/compleanni", headers=H)
    assert r.status_code == 200
    assert "Oggi compie gli anni Luca" in json.loads(seen[0].content)["body"]


def test_compleanni_undelivered_is_502(client, fake):
    _birthdays(fake, [{"id": 7, "name": "Luca"}])
    fake.llm_reply("auguri")
    r = client.post("/v1/internal/jobs/compleanni", headers=H)
    assert r.status_code == 502 and r.json()["status"] == "undelivered"
    assert jobs.last_results()["compleanni"]["status"] == "undelivered"


def test_compleanni_source_error_is_500(client, fake):
    fake.routes["GET mem0/v1/crm/birthdays-today"] = lambda req: httpx.Response(503)
    r = client.post("/v1/internal/jobs/compleanni", headers=H)
    assert r.status_code == 500 and r.json()["status"] == "error"


def test_compleanni_dry_run_does_not_send(client, fake, tmp_path):
    _register(tmp_path)
    seen = _ntfy(fake)
    _birthdays(fake, [{"id": 7, "name": "Luca"}])
    fake.llm_reply("auguri a Luca")
    r = client.post("/v1/internal/jobs/compleanni", headers=H, json={"dry_run": True})
    assert r.status_code == 200 and r.json()["users"]["erin"]["text"] == "auguri a Luca"
    assert seen == []


# ── briefing ────────────────────────────────────────────────────────────────

TODAY = {"date": "2026-10-07", "user_id": "erin",
         "events": [{"start": "2026-10-07T07:30:00Z", "summary": "Dentista", "location": "Springfield"},
                    {"start": "2026-10-08T09:00:00Z", "summary": "Domani, non oggi"}],
         "tasks": {"overdue": [{"title": "Pagare bollo", "due_date": "2026-10-01"}],
                   "due_soon": [], "open_count": 12, "top": []},
         "birthdays": [{"name": "Marie"}], "reminders": [], "journal": None}


def _today(fake):
    fake.routes["GET mem0/v1/today"] = lambda req: httpx.Response(200, json=TODAY)


def _at(monkeypatch, hhmm):
    h, m = map(int, hhmm.split(":"))
    monkeypatch.setattr(jobs, "_now", lambda: datetime(2026, 10, 7, h, m, tzinfo=ZoneInfo("Europe/Paris")))


@pytest.mark.lang("it")
def test_briefing_scheduled_respects_user_time_and_once_a_day(client, fake, tmp_path, monkeypatch):
    _register(tmp_path)
    seen = _ntfy(fake)
    _today(fake)
    _at(monkeypatch, "07:00")
    r = client.post("/v1/internal/jobs/briefing", headers=H)
    assert r.status_code == 200 and r.json()["users"]["erin"]["skipped"].startswith("not yet")
    assert seen == []
    _at(monkeypatch, "08:45")
    fake.llm_reply("- 09:30 Dentista a Springfield\n- Scaduto: Pagare bollo\n- Compleanno di Marie")
    r = client.post("/v1/internal/jobs/briefing", headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["delivered"] == 1
    sent = json.loads(seen[0].content)
    # ERI Agenda (SPEC §35): the notification opens the brief's conversation
    assert sent["type"] == "briefing" and sent["deep_link"].startswith("brain://chat/")
    assert sent["title"].startswith("Buongiorno — mercoledì 7 ottobre")
    # i dati passati al modello: solo l'agenda di OGGI, ora locale
    prompt = fake.llm_requests[0]["messages"][1]["content"]
    assert "09:30 Dentista" in prompt and "Domani, non oggi" not in prompt and "Pagare bollo" in prompt
    assert "tools" not in fake.llm_requests[0]
    # secondo giro dello stesso giorno: niente doppione
    r = client.post("/v1/internal/jobs/briefing", headers=H)
    assert r.json()["users"]["erin"]["skipped"] == "already sent today" and len(seen) == 1


def test_briefing_is_written_in_the_persons_language(client, fake, tmp_path, monkeypatch):
    """Language policy: the title, the date words and the instruction language follow the person's setting."""
    import asyncio
    from assist import chat_prefs
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
    asyncio.run(chat_prefs.put("erin", content_language="fr"))
    _register(tmp_path)
    seen = _ntfy(fake)
    _today(fake)
    _at(monkeypatch, "08:45")
    fake.llm_reply("- 09h30 Dentiste")
    r = client.post("/v1/internal/jobs/briefing", headers=H)
    assert r.status_code == 200, r.text
    assert json.loads(seen[0].content)["title"].startswith("Bonjour — mercredi 7 octobre")
    req = fake.llm_requests[0]["messages"]
    assert "French" in req[0]["content"] and "Nous sommes mercredi 7 octobre" in req[1]["content"]


def test_brief_day_label_in_each_language():
    d = datetime(2026, 10, 7, 8, 0)
    assert [jobs.day_label(d, c) for c in ("it", "en", "fr")] == ["mercoledì 7 ottobre", "Wednesday 7 October",
                                                                  "mercredi 7 octobre"]
    assert jobs.day_label(d, "xx") == "Wednesday 7 October"


def test_briefing_user_pref_time_and_opt_in_out(client, fake, tmp_path, monkeypatch):
    import asyncio
    _register(tmp_path)
    _register(tmp_path, "cleo", "upCleo1")
    se, sc = _ntfy(fake), _ntfy(fake, "upCleo1")
    _today(fake)
    asyncio.run(notify.set_user_prefs("cleo", briefing_time="07:15", briefing_enabled=True))
    asyncio.run(notify.set_user_prefs("erin", briefing_enabled=False))
    _at(monkeypatch, "07:20")
    r = client.post("/v1/internal/jobs/briefing", headers=H)
    assert r.status_code == 200, r.text
    assert set(r.json()["users"]) == {"cleo"} and len(sc) == 1 and se == []


def test_briefing_now_mode_and_fallback_text(client, fake, tmp_path, monkeypatch):
    _register(tmp_path)
    seen = _ntfy(fake)
    _today(fake)
    _at(monkeypatch, "06:00")
    fake.llm_queue.append({"choices": [{"message": {"content": ""}}]})   # LLM vuoto -> ripiego
    r = client.post("/v1/internal/jobs/briefing", headers=H, json={"mode": "now"})
    assert r.status_code == 200, r.text
    body = json.loads(seen[0].content)["body"]
    assert "Dentista" in body and "Pagare bollo" in body


def test_briefing_whatsapp_pref_without_bridge_falls_back(client, fake, tmp_path, monkeypatch):
    import asyncio
    _register(tmp_path)
    seen = _ntfy(fake)
    _today(fake)
    asyncio.run(notify.set_user_prefs("erin", {"briefing": "whatsapp"}))
    _at(monkeypatch, "09:00")
    fake.llm_reply("briefing")
    r = client.post("/v1/internal/jobs/briefing", headers=H)
    d = r.json()["users"]["erin"]["delivery"]
    assert r.status_code == 200 and d["requested"] == "whatsapp" and d["fallback_used"] and len(seen) == 1


def test_briefing_ignores_stale_sleep(client, fake, tmp_path, monkeypatch):
    _register(tmp_path)
    _ntfy(fake)
    _today(fake)
    _at(monkeypatch, "09:00")
    fake.routes["GET mem0/v1/health/wearables"] = lambda req: httpx.Response(200, json={"ultimi": {
        "sleep": {"valore": 87, "quando": "2026-09-19T07:00:00"},
        "recovery": {"valore": 60, "quando": "2026-10-07T06:00:00"}}})
    fake.llm_reply("ok")
    r = client.post("/v1/internal/jobs/briefing", headers=H, json={"dry_run": True})
    assert r.json()["users"]["erin"]["facts"]["sonno"] == "recovery 60"


def test_briefing_weather_uses_home_without_briefing_place(fake, monkeypatch):
    """21/10: `BRIEFING_PLACE` vuoto = località vuota = «dove sono adesso» con
    `ctx` None -> AttributeError, e il briefing usciva senza meteo."""
    import asyncio
    monkeypatch.delenv("BRIEFING_PLACE", raising=False)
    monkeypatch.delenv("WEATHER_DEFAULT_LOCATION", raising=False)
    monkeypatch.setenv("WEATHER_HOME_NAME", "Torino")
    monkeypatch.setenv("WEATHER_HOME_LAT", "45.07")
    monkeypatch.setenv("WEATHER_HOME_LON", "7.69")
    fake.routes["GET api.open-meteo.com/v1/forecast"] = lambda req: httpx.Response(200, json={
        "current": {"temperature_2m": 14.2, "weather_code": 3, "wind_speed_10m": 5},
        "daily": {"time": ["2026-10-07"], "weather_code": [61], "temperature_2m_min": [9],
                  "temperature_2m_max": [16], "precipitation_probability_max": [70],
                  "precipitation_sum": [3.1], "wind_speed_10m_max": [12]}})
    line = asyncio.run(jobs._weather_line())
    assert "Torino" in line and "14.2°C" in line and "pioggia debole" in line


def test_briefing_weather_empty_without_any_place(fake, monkeypatch):
    import asyncio
    for k in ("BRIEFING_PLACE", "WEATHER_DEFAULT_LOCATION", "WEATHER_HOME_NAME",
              "WEATHER_HOME_LAT", "WEATHER_HOME_LON"):
        monkeypatch.delenv(k, raising=False)
    assert asyncio.run(jobs._weather_line()) == ""
@pytest.mark.lang("it")      # asserts the Italian server texts
def test_briefing_retry_reuses_the_same_brief_and_alerts_once(client, fake, tmp_path, monkeypatch):
    """Token revocato -> il cron ritentava ogni 15 minuti e ogni giro rifaceva
    il briefing con l'LLM, lo ripubblicava e aggiungeva una voce «Non
    consegnata» nell'archivio (decine in una mattina), con un avviso ntfy a
    ogni giro."""
    from assist import inbox
    monkeypatch.setenv("NOTIFY_INBOX_STORE", str(tmp_path / "inbox.sqlite"))
    _today(fake)
    _at(monkeypatch, "08:45")
    fake.llm_reply("Il tuo briefing")
    r = client.post("/v1/internal/jobs/briefing", headers=H)        # nessun dispositivo
    assert r.status_code == 502, r.text
    d = r.json()
    assert d["status"] == "undelivered" and "nessun dispositivo registrato" in d["detail"]
    assert "resta nelle Notifiche" in d["detail"]
    nid = d["users"]["erin"]["delivery"]["notification_id"]
    assert len(fake.llm_requests) == 1

    _at(monkeypatch, "09:00")
    r = client.post("/v1/internal/jobs/briefing", headers=H)        # stesso esito: niente nuovo avviso
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "undelivered" and d["already_reported"] is True
    assert d["users"]["erin"]["retry"] is True
    assert d["users"]["erin"]["delivery"]["notification_id"] == nid
    assert len(fake.llm_requests) == 1                                # niente LLM al nuovo tentativo
    rows = inbox.list_for("erin")["results"]
    assert [x["id"] for x in rows] == [nid] and rows[0]["status"] == "undelivered"

    _register(tmp_path)                                               # l'app si registra di nuovo
    seen = _ntfy(fake)
    _at(monkeypatch, "09:15")
    r = client.post("/v1/internal/jobs/briefing", headers=H)
    assert r.status_code == 200 and r.json()["delivered"] == 1, r.text
    sent = json.loads(seen[0].content)
    assert sent["body"] == "Il tuo briefing" and sent["notification_id"] == nid
    rows = inbox.list_for("erin")["results"]
    assert [x["id"] for x in rows] == [nid] and rows[0]["status"] == "delivered"
    _at(monkeypatch, "09:30")
    r = client.post("/v1/internal/jobs/briefing", headers=H)
    assert r.json()["users"]["erin"]["skipped"] == "already sent today" and len(seen) == 1


def test_briefing_pending_of_yesterday_is_not_retried(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("NOTIFY_INBOX_STORE", str(tmp_path / "inbox.sqlite"))
    (tmp_path / "jobs.json").write_text(json.dumps({"briefing_pending": {"erin": {
        "date": "2026-10-06", "title": "Buongiorno — martedì 6 ottobre", "body": "vecchio",
        "deep_link": "brain://today", "notification_id": None}}}))
    _register(tmp_path)
    seen = _ntfy(fake)
    _today(fake)
    _at(monkeypatch, "08:45")
    fake.llm_reply("nuovo")
    r = client.post("/v1/internal/jobs/briefing", headers=H)
    assert r.status_code == 200 and json.loads(seen[0].content)["body"] == "nuovo"


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_explain_revoked_token():
    res = notify.DeliveryResult(user_id="erin", category="briefing", requested="push", channels={
        "push": {"ok": False, "error": "registration made with a revoked token: the app must re-register"},
        "whatsapp": {"ok": False, "error": "whatsapp not available"}})
    why = notify.explain(res)
    assert why.startswith("push: token del dispositivo revocato, riapri l'app")
    assert "whatsapp: non collegato" in why
