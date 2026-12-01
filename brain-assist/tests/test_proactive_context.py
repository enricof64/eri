# SPDX-License-Identifier: AGPL-3.0-only
"""«Luoghi e tempi» (SPEC §176): leave-time alerts from the calendar and the
local router, place triggers from the phone, the controls, and the noise of a
simulated day. Invented places, a traffic-free fake router, fake notifications,
no network."""
import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from assist import llm, notify
from conftest import bearer
from assist.proactive import context, engine, prefs, store

TZ = ZoneInfo("Europe/Paris")
U = "erin"
HOME = (10.1000, -30.2000)
WORK = (10.1300, -30.2600)
SHOP = (10.1050, -30.2100)
CLINIC = (10.1200, -30.2400)


def at(h, m=0, day=10):
    return datetime(2026, 3, day, h, m, tzinfo=TZ).timestamp()


def iso(h, m=0, day=10):
    return datetime(2026, 3, day, h, m, tzinfo=TZ).isoformat()


class Sent:
    def __init__(self):
        self.items = []

    async def __call__(self, uid, payload, channel=None, *, category=None, source=None, **kw):
        self.items.append({"user": uid, "category": category, "source": source, **payload})
        return notify.DeliveryResult(user_id=uid, category=category or "job", requested="push", delivered=True,
                                     channels={"push": {"ok": True}})


class Router:
    """Traffic-free fake Valhalla: straight line at 30 km/h (auto), 4.8 km/h on foot."""

    def __init__(self):
        self.calls = []
        self.down = False

    async def __call__(self, a, b, mode):
        self.calls.append((a, b, mode))
        if self.down:
            return None
        kmh = {"auto": 30.0, "bicycle": 15.0, "pedestrian": 4.8}[mode]
        return context.distance_m(a, b) / 1000 / kmh * 3600


GEO = {"Studio dentistico, Via Finta 1": CLINIC, "Ufficio, Corso Inventato 9": WORK,
       "Via del Mercato 3": SHOP, "Piazza Immaginaria 5": HOME}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PROACTIVE_STORE", str(tmp_path / "pro.sqlite"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.delenv("WEATHER_HOME_LAT", raising=False)
    monkeypatch.delenv("WEATHER_HOME_LON", raising=False)
    store._READY.clear()
    sent, router = Sent(), Router()
    geocalls = []

    async def geocode(addr):
        geocalls.append(addr)
        hit = GEO.get(addr)
        return {"lat": hit[0], "lon": hit[1], "label": addr} if hit else None

    async def no_dawarich(uid):
        return None

    monkeypatch.setattr(notify, "notify", sent)
    monkeypatch.setattr(context, "_route", router)
    monkeypatch.setattr(context, "geocode", geocode)
    monkeypatch.setattr("assist.here._dawarich", no_dawarich)
    monkeypatch.setattr(engine, "infra_user", lambda: U)
    monkeypatch.setattr(engine, "_ops_ready", lambda: False)

    async def no_llm(*a, **k):
        raise AssertionError("no LLM by default")

    monkeypatch.setattr(engine, "_llm", no_llm)
    llm.reset_admission()
    yield sent, router, geocalls
    llm.reset_admission()


PLACES = [{"name": "Casa", "kind": "home", "address": "Piazza Immaginaria 5"},
          {"name": "Ufficio", "kind": "work", "address": "Ufficio, Corso Inventato 9"},
          {"name": "Mercato", "kind": "shop", "address": "Via del Mercato 3"}]


def setup(uid=U, **fields):
    base = {"leave_alerts": True, "place_triggers": True, "places": PLACES}
    base.update(fields)
    return asyncio.run(context.put(uid, base))


def ids(uid=U):
    return {p["kind"]: p["id"] for p in context.get(uid)["places"]}


def calendar(monkeypatch, events):
    reads = []

    async def cal(uid, start=None, end=None):
        reads.append((uid, start, end))
        return {"events": events}

    monkeypatch.setattr("assist.brain.calendar_events", cal)
    return reads


def run(coro):
    return asyncio.run(coro)


# ── settings ────────────────────────────────────────────────────────────────

def test_defaults_ship_off_and_places_are_geocoded_once(env):
    sent, router, geocalls = env
    c = context.get(U)
    assert c["leave_alerts"] is False and c["place_triggers"] is False and c["places"] == []
    assert context.active(U) == {"leave": False, "places": False}
    c = setup()
    assert [p["kind"] for p in c["places"]] == ["home", "work", "shop"]
    assert c["places"][2]["radius_m"] == 80 and (c["places"][0]["lat"], c["places"][0]["lon"]) == HOME
    assert len(geocalls) == 3
    # saving again with the same addresses: no new geocoder call
    run(context.put(U, {"places": c["places"] + [{"name": "Palestra", "kind": "other", "lat": 10.2, "lon": 7.3}]}))
    assert len(geocalls) == 3 and len(context.get(U)["places"]) == 4


def test_settings_validation(env):
    from assist.errors import ApiError
    for bad in ({"leave_margin_min": 99}, {"leave_mode": "jet"}, {"bogus": 1}, {"leave_alerts": "yes"},
                {"places": [{"name": "X", "kind": "shop"}]},
                {"places": [{"name": "Y", "address": "Nowhere 0"}]},
                {"places": [{"name": "Z", "lat": 10.0, "lon": 7.0, "radius_m": 5}]}):
        with pytest.raises(ApiError):
            run(context.put(U, bad))


# ── leave-time alerts ──────────────────────────────────────────────────────

def test_filters_all_day_online_no_place_and_unknown_place(env, monkeypatch):
    setup()
    calendar(monkeypatch, [
        {"uid": "a", "summary": "Ferie", "start": "2026-03-10", "all_day": True, "location": "Via Finta 1"},
        {"uid": "b", "summary": "Call", "start": iso(15), "location": "https://meet.example/abc"},
        {"uid": "c", "summary": "Riunione", "start": iso(15), "location": "Sala 2",
         "description": "Join: https://teams.microsoft.com/l/x"},
        {"uid": "d", "summary": "Pranzo", "start": iso(13), "location": ""},
        {"uid": "e", "summary": "Boh", "start": iso(14), "location": "Luogo che non esiste"},
        {"uid": "f", "summary": "Dentista", "start": iso(15), "location": "Studio dentistico, Via Finta 1"},
        {"uid": "g", "summary": "Domani", "start": iso(15, day=11), "location": "Studio dentistico, Via Finta 1"},
    ])
    assert run(context.scan_calendar(U, context.get(U), at(12))) == 1
    rows = {e["key"].split("|")[0]: e for e in store.day_events(U, at(0), at(23))}
    assert set(rows) == {"leave:b", "leave:c", "leave:e", "leave:f"}
    assert rows["leave:b"]["rule"] == rows["leave:c"]["rule"] == "evento online"
    assert rows["leave:e"]["rule"] == "luogo non trovato"
    assert rows["leave:f"]["status"] == "queued" and rows["leave:f"]["due"] == at(13, 30)
    # a second scan adds nothing
    assert run(context.scan_calendar(U, context.get(U), at(12, 30))) == 0


def test_leave_time_computed_twice_one_push_with_navigation(env, monkeypatch):
    sent, router, _ = env
    setup(leave_margin_min=10)
    calendar(monkeypatch, [{"uid": "f", "summary": "Dentista", "start": iso(15),
                            "location": "Studio dentistico, Via Finta 1"}])
    run(context.tick(U, at(12)))
    assert router.calls == [] and sent.items == []
    # T-90: first route (from home: nothing says otherwise), no push yet
    run(context.tick(U, at(13, 30)))
    assert len(router.calls) == 1 and sent.items == []
    ev = store.queued(U, "calendar")[0]
    minutes = ev["data"]["minutes"]
    leave_at = at(15) - (minutes + 10) * 60
    assert ev["due"] == pytest.approx(min(at(14, 30), leave_at - 15 * 60))
    # the refresh: second route and the one push
    run(context.tick(U, ev["due"]))
    assert len(router.calls) == 2 and len(sent.items) == 1
    n = sent.items[0]
    hhmm = datetime.fromtimestamp(leave_at, TZ).strftime("%H:%M")
    assert n["title"] == f"Parti alle {hhmm}" and n["category"] == "reminder" and n["source"] == "proactive:leave"
    assert f"{minutes} min in auto + 10 di margine" in n["body"] and "Dentista" in n["body"] and "15:00" in n["body"]
    assert n["deep_link"].startswith("brain://navigate?lat=10.120000&lon=-30.240000&label=Studio%20dentistico")
    # nothing more for that event
    run(context.tick(U, ev["due"] + 600))
    assert len(sent.items) == 1 and len(router.calls) == 2
    assert context.counters(U, at(15))["router_calls"] == 2


def test_short_notice_event_pushes_at_once_and_late_says_so(env, monkeypatch):
    sent, router, _ = env
    setup(leave_margin_min=0)
    calendar(monkeypatch, [{"uid": "f", "summary": "Dentista", "start": iso(15),
                            "location": "Studio dentistico, Via Finta 1"}])
    run(context.tick(U, at(14, 56)))           # seen late: the leaving time (14:50) is gone
    assert len(router.calls) == 1 and len(sent.items) == 1
    assert sent.items[0]["title"] == "Parti adesso: sei in ritardo di 6 min"


def test_already_there_and_origin_from_the_phone_state(env, monkeypatch):
    sent, router, _ = env
    setup()
    k = ids()
    calendar(monkeypatch, [{"uid": "w", "summary": "Riunione", "start": iso(15), "location": "Ufficio"}])
    # the phone says the person is at work: the event is at work → no alert, no router
    run(context.on_fence(U, k["work"], "enter", at(9)))
    run(context.tick(U, at(13, 30)))
    assert router.calls == [] and sent.items == []
    assert store.day_events(U, at(0), at(23))[0]["outcome"].startswith("sei già sul posto")


def test_origin_is_the_current_place(env, monkeypatch):
    sent, router, _ = env
    setup()
    run(context.on_fence(U, ids()["work"], "enter", at(9)))
    calendar(monkeypatch, [{"uid": "f", "summary": "Dentista", "start": iso(15),
                            "location": "Studio dentistico, Via Finta 1"}])
    run(context.tick(U, at(13, 30)))
    assert router.calls[0][0] == WORK


def test_entering_the_event_place_cancels_the_alert(env, monkeypatch):
    sent, router, _ = env
    setup()
    calendar(monkeypatch, [{"uid": "f", "summary": "Dentista", "start": iso(15),
                            "location": "Studio dentistico, Via Finta 1"}])
    run(context.tick(U, at(13, 30)))
    g = context.geofences(U, at(13, 31))
    ev_fence = [f for f in g["fences"] if f["kind"] == "event"]
    assert len(ev_fence) == 1 and ev_fence[0]["name"] == "Dentista"
    r = run(context.on_fence(U, ev_fence[0]["id"], "enter", at(13, 40)))
    assert r["handled"] == "event_reached" and r["version"] != g["version"]
    run(context.tick(U, at(14, 40)))
    assert sent.items == []


def test_router_down_retries_once_then_gives_up_quietly(env, monkeypatch):
    sent, router, _ = env
    router.down = True
    setup()
    calendar(monkeypatch, [{"uid": "f", "summary": "Dentista", "start": iso(15),
                            "location": "Studio dentistico, Via Finta 1"}])
    run(context.tick(U, at(13, 30)))
    run(context.tick(U, at(14, 30)))
    assert len(router.calls) == 2 and sent.items == []
    assert store.day_events(U, at(0), at(23))[0]["status"] == "failed"


def test_no_home_no_position_no_alert(env, monkeypatch):
    sent, router, _ = env
    run(context.put(U, {"leave_alerts": True}))
    calendar(monkeypatch, [{"uid": "f", "summary": "Dentista", "start": iso(15),
                            "location": "Studio dentistico, Via Finta 1"}])
    run(context.tick(U, at(13, 30)))
    assert router.calls == [] and sent.items == []
    assert "imposta casa" in store.day_events(U, at(0), at(23))[0]["outcome"]


def test_leave_alerts_off_or_proactive_off_read_nothing(env, monkeypatch):
    setup(leave_alerts=False)
    reads = calendar(monkeypatch, [])
    run(context.tick(U, at(12)))
    run(prefs.put(U, {"enabled": False}))
    run(context.put(U, {"leave_alerts": True}))
    run(engine.tick_user(U, at(13)))
    assert reads == []


def test_optional_llm_phrasing_is_budgeted(env, monkeypatch):
    sent, router, _ = env
    calls = []

    async def fake_llm(messages, max_tokens, rf):
        calls.append(rf["json_schema"]["name"])
        return json.dumps({"text": "Esci alle 14:20 per il dentista delle 15:00."}), {"prompt_tokens": 60,
                                                                                    "completion_tokens": 15}

    monkeypatch.setattr(engine, "_llm", fake_llm)
    setup(llm_phrasing=True, leave_margin_min=0)
    calendar(monkeypatch, [{"uid": "f", "summary": "Dentista", "start": iso(15),
                            "location": "Studio dentistico, Via Finta 1"}])
    run(context.tick(U, at(14, 50)))
    assert calls == ["leave_phrase"] and sent.items[0]["body"].startswith("Esci alle")
    assert store.calls_since(U, at(0)) == 1


# ── place triggers ──────────────────────────────────────────────────────────

def test_geofences_list_for_the_phone(env, client, fake):
    fake.add_token("sbmcp_erin", U, [U, "family"], name="phone")
    r = client.get("/v1/proactive/geofences", headers=bearer("sbmcp_erin"))
    assert r.status_code == 200 and r.json()["active"] is False and r.json()["fences"] == []
    setup()
    d = client.get("/v1/proactive/geofences", headers=bearer("sbmcp_erin")).json()
    assert d["active"] is True and [f["kind"] for f in d["fences"]] == ["home", "work", "shop"]
    assert set(d["fences"][0]) == {"id", "name", "kind", "lat", "lon", "radius_m"} and d["version"]


def test_install_home_is_a_fence_when_none_is_set(env, monkeypatch):
    monkeypatch.setenv("WEATHER_HOME_LAT", "10.1")
    monkeypatch.setenv("WEATHER_HOME_LON", "-30.2")
    run(context.put(U, {"place_triggers": True}))
    assert [f["id"] for f in context.geofences(U)["fences"]] == ["home"]


def test_shop_enter_reminds_the_list_once(env, monkeypatch):
    sent, router, _ = env
    setup()

    async def items(uid):
        return ["latte", "pane", "uova", "mele", "caffè", "riso", "olio", "sale"]

    monkeypatch.setattr(context, "shopping_items", items)
    shop = ids()["shop"]
    r = run(context.on_fence(U, shop, "enter", at(18)))
    assert r["handled"] == "shopping" and len(sent.items) == 1
    assert sent.items[0]["title"] == "Ricordati la spesa: Mercato"
    assert sent.items[0]["body"] == "Sulla lista: latte, pane, uova, mele, caffè, riso e altre 2."
    assert sent.items[0]["deep_link"] == "brain://tasks/list/spesa"
    run(context.on_fence(U, shop, "exit", at(18, 20)))
    r = run(context.on_fence(U, shop, "enter", at(19)))          # back within 3 h: no repeat
    assert r["reason"] == "cooldown" and len(sent.items) == 1
    assert router.calls == []


def test_shop_with_empty_list_says_nothing(env, monkeypatch):
    sent, _, _ = env
    setup()

    async def none(uid):
        return []

    monkeypatch.setattr(context, "shopping_items", none)
    assert run(context.on_fence(U, ids()["shop"], "enter", at(18)))["reason"] == "empty_list"
    assert sent.items == []


def test_arrive_home_summary_only_when_there_is_something(env, monkeypatch):
    sent, router, _ = env
    setup()

    async def tasks(uid):
        return []

    async def nobody(uid):
        return []

    monkeypatch.setattr(context, "home_tasks", tasks)
    monkeypatch.setattr(context, "household", nobody)
    home = ids()["home"]
    run(context.on_fence(U, home, "exit", at(8)))
    r = run(context.on_fence(U, home, "enter", at(18)))
    assert r["reason"] == "nothing_to_say" and sent.items == []
    # a delivery notice in today's mail and a task «a casa»
    store.ingest(U, "mail", "k1", "Corriere — Il tuo pacco è in consegna", "", status="digest",
                 data={"subject": "Il tuo pacco è in consegna"}, now=at(10))
    store.ingest(U, "mail", "k2", "Shop — Saldi", "", status="dropped", data={"subject": "Saldi"}, now=at(10))

    async def tasks2(uid):
        return ["Annaffiare le piante"]

    monkeypatch.setattr(context, "home_tasks", tasks2)
    run(context.on_fence(U, home, "exit", at(19)))
    r = run(context.on_fence(U, home, "enter", at(21)))
    assert r["handled"] == "home_summary"
    assert sent.items[0]["body"] == "Pacchi: «Il tuo pacco è in consegna».\nDa fare a casa: Annaffiare le piante."
    # a quick trip out (bins, 5 min): no summary
    run(context.on_fence(U, home, "exit", at(21, 30)))
    assert run(context.on_fence(U, home, "enter", at(21, 35)))["reason"] == "short_trip"


def test_household_return_needs_the_other_persons_opt_in(env, monkeypatch):
    sent, router, _ = env
    setup()                                   # erin
    setup("cleo")                             # cleo, announce_return off
    regs = {"users": {U: {"kind": "human", "memberships": ["family"], "display_name": "Erin"},
                      "cleo": {"kind": "human", "memberships": ["family"], "display_name": "Cleo"}}}

    async def reg():
        return regs

    async def none(uid):
        return []

    monkeypatch.setattr("assist.brain.registry", reg)
    monkeypatch.setattr(context, "home_tasks", none)
    cw = ids("cleo")["work"]
    assert run(context.on_fence("cleo", cw, "exit", at(18)))["reason"] == "no_rule"
    assert run(context.on_fence(U, ids()["home"], "enter", at(18, 10)))["reason"] == "nothing_to_say"
    run(context.put("cleo", {"announce_return": True}))
    assert run(context.on_fence("cleo", cw, "exit", at(19)))["handled"] == "return_announced"
    assert len(router.calls) == 1                         # work → home, once
    run(context.on_fence(U, ids()["home"], "exit", at(19, 1)))
    r = run(context.on_fence(U, ids()["home"], "enter", at(20, 50)))
    assert r["handled"] == "home_summary" and sent.items[-1]["body"].startswith("Cleo ha lasciato il lavoro alle 19:00")
    assert "a casa verso le" in sent.items[-1]["body"]


def test_quiet_hours_unknown_fence_repeat_and_off(env, monkeypatch):
    sent, _, _ = env
    setup()

    async def items(uid):
        return ["latte"]

    monkeypatch.setattr(context, "shopping_items", items)
    shop = ids()["shop"]
    assert run(context.on_fence(U, shop, "enter", at(23)))["reason"] == "quiet"
    assert run(context.on_fence(U, "nope0000", "enter", at(12)))["reason"] == "unknown_fence"
    assert run(context.on_fence(U, shop, "exit", at(12)))["reason"] == "no_rule"
    assert run(context.on_fence(U, shop, "exit", at(12, 1)))["reason"] == "repeat"
    run(context.put(U, {"place_triggers": False}))
    assert run(context.on_fence(U, shop, "enter", at(12, 30)))["reason"] == "off"
    assert sent.items == []


def test_no_location_history_is_kept(env, monkeypatch):
    setup()

    async def none(uid):
        return []

    monkeypatch.setattr(context, "shopping_items", none)
    k = ids()
    for i, (f, t) in enumerate([("home", "exit"), ("shop", "enter"), ("shop", "exit"), ("work", "enter")]):
        run(context.on_fence(U, k[f], t, at(9, i * 10)))
    assert store.day_events(U, at(0), at(23)) == []          # nothing in the log
    assert set(context.where(U, at(10))) == {k["work"]}       # one state, overwritten
    assert context.where(U, at(23)) == {}                     # forgotten after 12 h
    assert context.counters(U, at(10))["fence_events"] == 4


def test_geofence_event_api_and_validation(env, client, fake):
    fake.add_token("sbmcp_erin", U, [U, "family"], name="phone")
    setup()
    shop = ids()["shop"]
    r = client.post("/v1/proactive/geofence-event", json={"fence_id": shop, "transition": "inside"},
                    headers=bearer("sbmcp_erin"))
    assert r.status_code == 422
    r = client.post("/v1/proactive/geofence-event", json={"fence_id": shop, "transition": "exit",
                                                          "lat": 1.0}, headers=bearer("sbmcp_erin"))
    assert r.status_code == 200 and r.json()["version"]


def test_context_prefs_api(env, client, fake):
    fake.add_token("sbmcp_erin", U, [U, "family"], name="phone")
    r = client.get("/v1/proactive/context", headers=bearer("sbmcp_erin"))
    assert r.status_code == 200 and r.json()["leave_alerts"] is False and r.json()["kinds"] == list(context.KINDS)
    r = client.put("/v1/proactive/context", json={"leave_alerts": True, "leave_margin_min": 15,
                                                  "places": [{"name": "Mercato", "kind": "shop",
                                                              "address": "Via del Mercato 3"}]},
                   headers=bearer("sbmcp_erin"))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["leave_margin_min"] == 15 and d["places"][0]["lat"] == SHOP[0] and d["active"]["leave"] is True
    r = client.put("/v1/proactive/context", json={"places": [{"name": "X", "address": "Nowhere"}]},
                   headers=bearer("sbmcp_erin"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "context.place_not_found"


# ── the noise of a simulated day (SPEC §176.5) ─────────────────────────────

def test_simulated_day_noise(env, monkeypatch):
    """One weekday: 6 calendar events (2 with a place, 1 online, 1 all-day, 2
    without place), a commute home → work → shop → home with GPS jitter
    filtered on the phone (the server sees only transitions), one tick a
    minute 07:00-23:00."""
    sent, router, _ = env
    setup()
    k = ids()

    async def items(uid):
        return ["latte", "pane"]

    async def none(uid):
        return []

    monkeypatch.setattr(context, "shopping_items", items)
    monkeypatch.setattr(context, "home_tasks", none)
    monkeypatch.setattr(context, "household", none)
    reads = calendar(monkeypatch, [
        {"uid": "1", "summary": "Dentista", "start": iso(11), "location": "Studio dentistico, Via Finta 1"},
        {"uid": "2", "summary": "Cliente", "start": iso(16), "location": "Ufficio, Corso Inventato 9"},
        {"uid": "3", "summary": "Standup", "start": iso(9, 30), "location": "https://meet.example/x"},
        {"uid": "4", "summary": "Compleanno", "start": "2026-03-10", "all_day": True, "location": "Casa"},
        {"uid": "5", "summary": "Telefonata", "start": iso(14), "location": ""},
        {"uid": "6", "summary": "Palestra", "start": iso(20), "location": ""},
    ])
    store.ingest(U, "mail", "k1", "Corriere — Consegna prevista oggi", "", status="digest",
                 data={"subject": "Consegna prevista oggi"}, now=at(7))
    moves = {at(8, 15): ("home", "exit"), at(8, 45): ("work", "enter"), at(10, 20): ("work", "exit"),
             at(11, 45): ("work", "enter"), at(17, 30): ("work", "exit"), at(17, 50): ("shop", "enter"),
             at(18, 10): ("shop", "exit"), at(18, 30): ("home", "enter")}
    t = at(7)
    while t < at(23):
        if t in moves:
            f, tr = moves[t]
            run(context.on_fence(U, k[f], tr, t))
        run(engine.tick_user(U, t))
        t += 60
    c = context.counters(U, at(23))
    pushes = [s["source"] for s in sent.items if s["source"] != "proactive:digest"]
    # 1 leave alert (dentist; the client meeting is at work, where the person is)
    assert pushes == ["proactive:leave", "proactive:place", "proactive:place"]
    assert c["fence_events"] == 8 and c["router_calls"] == 2 and c["llm_calls"] == 0
    assert c["calendar_reads"] == len(reads) == 32               # every 30 min, 07:00-23:00
    assert store.calls_since(U, at(0)) == 0
