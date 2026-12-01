# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §177: the «Briefing» chip of the «ERI Brain» widget — the day's
assembly, the agenda fingerprint and the data-only «today changed» push."""
import asyncio
import json
from datetime import datetime

import httpx
import pytest

from conftest import bearer

from assist import jobs, notify, push
from assist.agenda import widget
from assist.agenda.widget import assemble, fingerprint, stale_devices, today_events

from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Paris")
NOW = datetime(2026, 10, 13, 8, 15, tzinfo=TZ)

EVENTS = [
    {"uid": "e1", "start": "2026-10-13T09:30:00+02:00", "end": "2026-10-13T10:30:00+02:00",
     "summary": "Dentista", "location": "Via Esempio 1"},
    {"uid": "e2", "start": "2026-10-13", "end": "2026-10-14", "all_day": True, "summary": "Ferie Sam"},
    {"uid": "e3", "start": "2026-10-14T09:00:00+02:00", "summary": "Domani"},
    {"uid": "e4", "start": "2026-10-12T22:00:00+02:00", "end": "2026-10-13T01:00:00+02:00",
     "summary": "Notte"},
    {"uid": "e5", "start": "2026-10-13T18:00:00+02:00", "summary": "Corsa"},
]
TODAY = {"date": "2026-10-13", "user_id": "erin", "events": EVENTS,
         "tasks": {"overdue": [{"id": "7", "title": "Pagare bollo", "due_date": "2026-10-01"}],
                   "due_soon": [{"ref": "t2", "title": "Chiamare idraulico", "due_date": "2026-10-13 14:00"},
                                {"id": "9", "title": "Più avanti", "due_date": "2026-10-15"}],
                   "open_count": 4, "top": []},
         "birthdays": [{"id": 3, "name": "Marie", "age": 40}],
         "reminders": [{"id": 1, "title": "Rinnovo carta", "next_expected_date": "2026-10-13"},
                       {"id": 2, "title": "Altro giorno", "next_expected_date": "2026-10-16"}],
         "journal": None}


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("AGENDA_WIDGET_STORE", str(tmp_path / "widget.json"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    push.reset()
    widget.reset()
    yield
    push.reset()
    widget.reset()


# ── assembly (pure) ─────────────────────────────────────────────────────────

def test_assemble_today_only_sorted_and_compact():
    out = assemble(TODAY, NOW, weather="Sereno, 14°", brief=None)
    assert out["date"] == "2026-10-13"
    assert [e["title"] for e in out["events"]] == ["Ferie Sam", "Notte", "Dentista", "Corsa"]
    dent = out["events"][2]
    assert (dent["time"], dent["end_time"], dent["place"], dent["uid"]) == ("09:30", "10:30", "Via Esempio 1", "e1")
    assert out["events"][0]["all_day"] and out["events"][0]["time"] is None
    assert out["events"][1]["time"] == "00:00"          # started yesterday
    assert [(t["title"], t["overdue"], t["time"]) for t in out["tasks"]] == [
        ("Pagare bollo", True, None), ("Chiamare idraulico", False, "14:00")]
    assert out["tasks"][1]["id"] == "t2"
    assert out["birthdays"] == [{"id": "3", "name": "Marie", "age": 40}]
    assert out["reminders"] == [{"id": "1", "title": "Rinnovo carta"}]
    assert out["weather"] == "Sereno, 14°"
    assert out["summary"] is None and out["conversation_id"] is None and out["errors"] == []


def test_summary_only_from_todays_brief():
    brief = {"date": "2026-10-13", "text": "- Dentista alle 9:30, poi idraulico\n- altro", "conversation_id": "c1"}
    out = assemble(TODAY, NOW, brief=brief)
    assert out["summary"] == "Dentista alle 9:30, poi idraulico" and out["conversation_id"] == "c1"
    old = assemble(TODAY, NOW, brief={**brief, "date": "2026-10-12"})
    assert old["summary"] is None and old["conversation_id"] is None


def test_failed_sections_are_named():
    out = assemble({**TODAY, "events": {"error": "caldav down"}, "birthdays": {"error": "x"}}, NOW)
    assert out["events"] == [] and out["birthdays"] == []
    assert out["errors"] == ["events", "birthdays"]


# ── the fingerprint ─────────────────────────────────────────────────────────

def _fp(events, now=NOW):
    return fingerprint(today_events(events, now.date(), TZ))


def test_fingerprint_follows_the_agenda_not_the_clock():
    base = _fp(EVENTS)
    assert _fp(list(reversed(EVENTS))) == base
    assert _fp(EVENTS, NOW.replace(hour=20)) == base                    # later the same day
    moved = [dict(EVENTS[0], start="2026-10-13T11:00:00+02:00", end="2026-10-13T12:00:00+02:00")] + EVENTS[1:]
    assert _fp(moved) != base
    assert _fp(EVENTS[1:]) != base                                      # cancelled
    assert _fp(EVENTS + [{"uid": "n", "start": "2026-10-13T12:00:00+02:00", "summary": "Pranzo"}]) != base
    assert _fp([dict(EVENTS[0], location="Altrove")] + EVENTS[1:]) != base
    assert _fp(EVENTS + [{"uid": "x", "start": "2026-10-20T12:00:00+02:00", "summary": "Lontano"}]) == base


def test_stale_devices_decision():
    devs = {"a": {"seen": 100, "day": "2026-10-13", "fp": "f1"},
            "b": {"seen": 100, "day": "2026-10-13", "fp": "f0"},
            "c": {"seen": 100, "day": "2026-10-13", "fp": "f0", "pushed": "2026-10-13:f1"},
            "d": {"seen": 100, "day": "2026-10-12", "fp": "f1"},
            "old": {"seen": 100 - 2 * 86400, "day": "2026-10-13", "fp": "f0"}}
    assert stale_devices(devs, "2026-10-13", "f1", 200) == ["b", "d"]


def test_watch_only_by_day_and_spaced():
    assert widget.due("u", NOW, 600)
    assert not widget.due("u", NOW.replace(hour=23, minute=30), 600)
    assert not widget.due("u", NOW.replace(hour=5), 600)
    widget._LAST_WATCH["u"] = NOW.timestamp() - 60
    assert not widget.due("u", NOW, 600)


# ── endpoint and watcher ────────────────────────────────────────────────────

def _tok(fake, user="erin"):
    fake.add_token(f"sbmcp_{user}", user, [user], name=f"app-{user}")
    return bearer(f"sbmcp_{user}")


def _setup(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_now", lambda: NOW)

    async def no_weather():
        return "Nuvoloso, 12°"
    monkeypatch.setattr(jobs, "_weather_line", no_weather)
    fake.routes["GET mem0/v1/today"] = lambda req: httpx.Response(200, json=TODAY)
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": "erin", "device_id": "d-erin", "instance": "", "app": "brain",
         "endpoint": "https://ntfy.example.com/upErin1?up=1", "updated": 1, "created": 1}]}))
    pushed = []
    fake.routes["POST ntfy.example.com/upErin1"] = lambda req: (pushed.append(json.loads(req.content)),
                                                                httpx.Response(200))[1]
    return pushed


def test_endpoint_is_person_only_and_records_the_device(client, fake, monkeypatch, tmp_path):
    h = _tok(fake)
    _setup(fake, monkeypatch, tmp_path)
    asyncio.run(notify.set_user_section("erin", "agenda", {"last_brief": {
        "date": "2026-10-13", "text": "Giornata leggera", "conversation_id": "c9"}}))
    r = client.get("/v1/agenda/widget?device_id=d-erin", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["weather"] == "Nuvoloso, 12°" and body["summary"] == "Giornata leggera"
    assert body["fp"] == _fp(EVENTS)
    stored = json.loads((tmp_path / "widget.json").read_text())
    assert stored["erin"]["d-erin"]["fp"] == body["fp"]
    # a bad device id is ignored, not stored
    client.get("/v1/agenda/widget?device_id=bad%20id", headers=h)
    assert list(json.loads((tmp_path / "widget.json").read_text())["erin"]) == ["d-erin"]
    fake.add_token("sbmcp_all", "all", ["all"], name="svc")
    assert client.get("/v1/agenda/widget", headers=bearer("sbmcp_all")).status_code == 403
    assert client.get("/v1/agenda/widget").status_code == 401


def test_watch_pushes_once_when_the_agenda_changes(client, fake, monkeypatch, tmp_path):
    h = _tok(fake)
    pushed = _setup(fake, monkeypatch, tmp_path)
    assert client.get("/v1/agenda/widget?device_id=d-erin", headers=h).status_code == 200
    cal = {"events": EVENTS}
    fake.routes["GET mem0/v1/calendar/events"] = lambda req: httpx.Response(200, json=cal)

    assert asyncio.run(widget.watch(NOW)) == 0                    # unchanged: silence
    cal["events"] = EVENTS[1:]                                     # the dentist is cancelled
    widget.reset()
    assert asyncio.run(widget.watch(NOW)) == 1
    assert pushed[-1]["type"] == "refresh" and pushed[-1]["body"] == ""
    widget.reset()
    assert asyncio.run(widget.watch(NOW)) == 0                    # told already
    assert len(pushed) == 1
    widget.reset()
    assert asyncio.run(widget.watch(NOW.replace(hour=23, minute=30))) == 0   # night


def test_watch_ignores_phones_that_never_asked(client, fake, monkeypatch, tmp_path):
    pushed = _setup(fake, monkeypatch, tmp_path)
    fake.routes["GET mem0/v1/calendar/events"] = lambda req: httpx.Response(200, json={"events": EVENTS})
    assert asyncio.run(widget.watch(NOW)) == 0 and pushed == []


def test_newsletter_points_plain_lines():
    from assist.news.digest import points
    text = ("# ERI News — mattina\n\n## Il punto\n- **Approvata** la [riforma](https://x.example.com)\n"
            "- Seconda notizia\n\n## Politica\n- altro")
    assert points(text) == ["Approvata la riforma", "Seconda notizia"]
    assert points("# T\n\nProsa.\n- uno\n- due", n=1) == ["uno"]
