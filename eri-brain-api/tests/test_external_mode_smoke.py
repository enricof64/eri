# SPDX-License-Identifier: MPL-2.0
"""External mode smoke: every native flag OFF, a fake external connector behind it, the REAL HTTP routes in front.

The rule (docs/dev/native-vs-connectors.md): choosing a native module is a choice. An install that selects none must keep
working with the existing systems behind connectors. `test_pim_golden.py` proves what the route FUNCTIONS answer; this file
proves what the ROUTES answer through the real middleware and authentication, which is where a route that 404s, a flag that
silently defaults to native, or a call that leaves for a service that is not there would show.

How it is built:
  * `shared/pim-golden/gen.py` supplies the invented dataset and the fakes of the external contacts service and of the
    CalDAV side (the same ones that freeze the contract), so no real service is touched and no new fake is written;
  * every native switch is deleted from the environment (`CRM_BACKEND`, `CALENDAR_BACKEND`, `PIM_API`, ...);
  * eri-pim is made FATAL: the client module raises if anything tries to reach it, and each test also checks the counter.
"""
import importlib.util
from pathlib import Path

import pytest

import conftest  # noqa: F401  (puts the service on sys.path)
from conftest import CALLERS

GOLDEN = Path(__file__).resolve().parents[2] / "shared" / "pim-golden"

NATIVE_SWITCHES = ("CRM_BACKEND", "CALENDAR_BACKEND", "PIM_API", "ERI_PIM_ENABLED", "PIM_ENABLED", "ERI_PIM_URL",
                   "ERI_PIM_ACTOR_SECRET")


def _gen():
    spec = importlib.util.spec_from_file_location("pim_golden_gen_smoke", GOLDEN / "gen.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _NativeCalled(AssertionError):
    pass


@pytest.fixture
def external(monkeypatch):
    """Everything native off, the fake external services up, eri-pim fatal. Yields (gen, hits): `hits` lists any attempt to
    reach eri-pim (it must stay empty)."""
    from brain_api import pim_client
    for k in NATIVE_SWITCHES:
        monkeypatch.delenv(k, raising=False)
    hits = []

    def fatal(*a, **k):
        hits.append(a[1:3])
        raise _NativeCalled("a native-off request tried to reach eri-pim")

    monkeypatch.setattr(pim_client, "call", fatal)
    monkeypatch.setattr(pim_client, "call_sync", fatal)
    monkeypatch.setattr(pim_client, "_request", fatal)
    gen = _gen()
    gen.setup()
    gen.Client.world = gen.World()
    try:
        yield gen, hits
    finally:
        gen.teardown()


def _names(gen):
    return {c["id"]: c for c in gen.DS["contacts"]}


# ── contacts: the external CRM answers, through the real routes ──────────────────────────────────────────────────────────
def test_contacts_through_the_http_routes_with_every_native_flag_off(client, external):
    gen, hits = external
    r = client.get("/v1/crm/contacts?user_id=alice", headers=CALLERS["alice-token"])
    assert r.status_code == 200, r.text
    body = r.json()
    ours = _names(gen)
    assert body["total"] == len(ours) and {c["id"] for c in body["contacts"]} == set(ours)
    assert all(c["complete_name"] for c in body["contacts"])               # the shape consumers read

    r = client.get("/v1/crm/contacts/1?user_id=alice", headers=CALLERS["alice-token"])
    assert r.status_code == 200, r.text
    card = r.json()
    assert card["contact"]["id"] == 1 and card["notes_error"] is False
    assert isinstance(card["notes"], list) and isinstance(card["activities"], list)
    # a sensitive fact note never leaves by default: it is in the fake's data and not in the answer
    assert 12 in {n["id"] for n in gen.Client.world.notes[1]}
    assert 12 not in {n["id"] for n in card["notes"]}
    assert hits == []


def test_contact_writes_reach_the_external_service_and_nothing_else(client, external):
    gen, hits = external
    h = CALLERS["alice-token"]
    r = client.post("/v1/crm/notes", headers=h, json={"contact_id": 3, "body": "smoke note", "user_id": "alice"})
    assert r.status_code == 200, r.text
    new = r.json()["id"]
    held = lambda: {n["id"]: n for ns in gen.Client.world.notes.values() for n in ns}  # noqa: E731
    assert "smoke note" in held()[new]["body"]
    r = client.delete(f"/v1/crm/notes/{new}?user_id=alice", headers=h)
    assert r.status_code == 200 and new not in held()
    r = client.post("/v1/crm/reminders", headers=h, json={"contact_id": 3, "title": "smoke", "initial_date": "2027-01-02",
                                                           "user_id": "alice"})
    assert r.status_code == 200, r.text
    assert client.get("/v1/crm/reminders?user_id=alice&days=400", headers=h).status_code == 200
    assert client.get("/v1/crm/phone-index?user_id=alice", headers=h).status_code == 200
    assert client.get("/v1/crm/birthdays-today?user_id=alice", headers=h).status_code == 200
    assert hits == []


def test_a_person_with_no_book_is_a_503_not_a_native_fallback(client, external):
    _, hits = external
    r = client.get("/v1/crm/contacts?user_id=carol", headers=CALLERS["service-all"])
    assert r.status_code in (503, 404, 403), r.text                         # never a 502 from a call to eri-pim
    assert hits == []


# ── calendar: the external CalDAV side answers ──────────────────────────────────────────────────────────────────────────
def test_calendar_through_the_http_routes_with_every_native_flag_off(client, external):
    gen, hits = external
    h = CALLERS["alice-token"]
    r = client.get("/v1/calendar/calendars?user_id=alice", headers=h)
    assert r.status_code == 200, r.text
    assert {c["name"] for c in r.json()["calendars"]} >= {"Personal"}
    r = client.get("/v1/calendar/events?user_id=alice&start=2026-12-20T00:00:00%2B01:00&end=2026-12-31T00:00:00%2B01:00", headers=h)
    assert r.status_code == 200, r.text
    uids = {e["uid"] for e in r.json()["events"]}
    assert {"ev-1", "ev-2", "ev-3"} <= uids
    r = client.get("/v1/calendar/events/ev-1?user_id=alice", headers=h)
    assert r.status_code == 200 and r.json()["summary"] == "Dentist"
    r = client.get("/v1/calendar/events/nope?user_id=alice", headers=h)
    assert r.status_code == 404
    assert hits == []


def test_calendar_writes_reach_the_external_calendar_only(client, external):
    gen, hits = external
    h = CALLERS["alice-token"]
    r = client.post("/v1/calendar/events", headers=h, json={
        "summary": "Smoke lunch", "start": "2026-12-28T12:00:00+01:00", "end": "2026-12-28T13:00:00+01:00",
        "calendar": "Personal", "user_id": "alice"})
    assert r.status_code == 200, r.text
    uid = r.json()["uid"]
    assert client.get(f"/v1/calendar/events/{uid}?user_id=alice", headers=h).json()["summary"] == "Smoke lunch"
    assert client.delete(f"/v1/calendar/events/{uid}?user_id=alice", headers=h).status_code == 200
    assert client.get(f"/v1/calendar/events/{uid}?user_id=alice", headers=h).status_code == 404
    assert hits == []


# ── the native-only routes are closed, and say so ──────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("method,path", [
    ("GET", "/v1/pim/people/7/heatmap"),
    ("GET", "/v1/pim/sync/links"),
    ("GET", "/v1/pim-sync/caldav/calendars?user_id=alice"),
])
def test_native_only_routes_are_off_and_nothing_leaves(client, external, method, path):
    _, hits = external
    r = client.request(method, path, headers=CALLERS["alice-token"])
    assert r.status_code == 404 and "pim.api_off" in r.text
    assert hits == []


def test_people_signals_say_the_backend_is_not_native_and_do_not_call_it(client, external):
    _, hits = external
    r = client.post("/v1/people/signals", headers=CALLERS["alice-token"], json={"user_id": "alice", "people": [1]})
    assert r.status_code == 503 and r.headers.get("X-Error-Code") == "people.pim_required"
    assert hits == []


# ── the aggregated reads that used to call the external services ────────────────────────────────────────────────────────
def test_today_and_timeline_do_not_need_the_native_service(client, external, monkeypatch):
    _, hits = external
    for path in ("/v1/today?user_id=alice", "/v1/timeline?user_id=alice"):
        r = client.get(path, headers=CALLERS["alice-token"])
        assert r.status_code < 500, (path, r.status_code, r.text[:200])
    assert hits == []


# ── the module table with the external connector configured ──────────────────────────────────────────────────────────────
def test_the_contacts_module_is_on_for_an_install_with_the_external_crm(client, external, monkeypatch):
    import brain_api.capabilities as C
    monkeypatch.setenv("MONICA_URL", "http://crm.example.test")

    async def assist():
        return None

    monkeypatch.setattr(C, "_assist_report", assist)
    C._CACHE.update({"exp": 0.0, "doc": None})
    r = client.get("/v1/capabilities", headers=CALLERS["service-all"])
    assert r.status_code == 200, r.text
    assert r.json()["modules"]["crm"] is True
