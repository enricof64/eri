# SPDX-License-Identifier: MPL-2.0
"""`/v1/booking/*` (the owner's API), the GDPR sweep, and the browser's proof-of-work against the server's verifier."""
import asyncio
import json
import os
import shutil
import subprocess

import pytest

from assist import erase
from assist.booking import antibot, busy, service, store
from booking_fixtures import FakeCalendar, next_monday, paris, setup_owner
from conftest import bearer


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOKING_STORE", str(tmp_path / "booking.sqlite"))
    monkeypatch.setenv("BOOKING_PUBLIC_BASE_URL", "https://book.example.org")
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    busy.reset()
    service.reset()
    antibot.reset()
    yield
    busy.reset()
    service.reset()


def tok(fake, user):
    fake.add_token(f"sbmcp_{user}", user, [user], name=f"app-{user}")
    return bearer(f"sbmcp_{user}")


def test_only_the_persons_own_token_works(client, fake):
    FakeCalendar(fake)
    assert client.get("/v1/booking/profile").status_code == 401
    fake.add_token("sbmcp_all", "all", ["all"], name="svc")
    r = client.get("/v1/booking/profile", headers=bearer("sbmcp_all"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "booking.person_only"
    assert client.get("/v1/booking/profile", headers=tok(fake, "erin")).json() == {"profile": None}


def test_set_up_through_the_api_and_two_people_stay_apart(client, fake):
    FakeCalendar(fake)
    h = tok(fake, "erin")
    r = client.put("/v1/booking/profile", json={"handle": "erin-demo", "display_name": "Erin Example", "enabled": True,
                                                "write_calendar": {"owner": "erin", "name": "Bookings"}}, headers=h)
    assert r.status_code == 200 and r.json()["profile"]["url"] == "https://book.example.org/b/erin-demo"
    sch = client.post("/v1/booking/schedules", json={"name": "Work", "tz": "Europe/Paris", "weekly": {"mon": [["09:00", "12:00"]]}}, headers=h).json()
    t = client.post("/v1/booking/types", json={"title": "Intro call", "slug": "intro", "schedule_id": sch["id"]}, headers=h)
    assert t.status_code == 200 and t.json()["confirm_mode"] == "manual" and t.json()["url"].endswith("/b/erin-demo/intro")   # safe default
    # a bad type is a precise 422
    assert client.post("/v1/booking/types", json={"title": "x", "duration_min": 3}, headers=h).status_code == 422
    assert client.post("/v1/booking/types", json={"title": "x", "sender_account": "somebody-elses"}, headers=h).status_code == 422
    # override a day, list, hold
    o = client.put(f"/v1/booking/schedules/{sch['id']}/overrides", json={"day": "2027-01-04", "kind": "replace", "windows": []}, headers=h)
    assert o.status_code == 200 and o.json()["overrides"][0]["windows"] == []
    assert client.delete(f"/v1/booking/schedules/{sch['id']}", headers=h).status_code == 409          # a type still uses it
    # the other person sees and touches nothing of it
    h2 = tok(fake, "cleo")
    assert client.get("/v1/booking/types", headers=h2).json() == {"types": []}
    assert client.get("/v1/booking/schedules", headers=h2).json() == {"schedules": []}
    assert client.patch(f"/v1/booking/types/{t.json()['id']}", json={"title": "mine now"}, headers=h2).status_code == 404
    assert client.delete(f"/v1/booking/types/{t.json()['id']}", headers=h2).status_code == 404
    assert client.put(f"/v1/booking/schedules/{sch['id']}", json={"name": "x"}, headers=h2).status_code == 404
    assert client.post(f"/v1/booking/types/{t.json()['id']}/invites", json={}, headers=h2).status_code == 404
    assert client.post("/v1/booking/bookings/bk_x/approve", headers=h2).status_code == 404


def test_the_options_the_ui_offers(client, fake, monkeypatch):
    FakeCalendar(fake)
    from assist import mailboxes, himalaya

    async def for_user(u, **_kw):
        return [himalaya.Account(name="box", email="erin@example.com", source="connector", owner="erin"),
                himalaya.Account(name="gmail-1", email="erin@gmail.example", source="google", owner="erin")]
    monkeypatch.setattr(mailboxes, "for_user", for_user)
    o = client.get("/v1/booking/options", headers=tok(fake, "erin")).json()
    assert [m["name"] for m in o["mailboxes"]] == ["box"]                                     # a read-only Gmail connection cannot send
    cals = {c["name"]: c for c in o["calendars"]}
    assert cals["Personal"]["default_busy"] and not cals["Holidays"]["default_busy"] and not cals["Family"]["default_busy"]
    assert o["public_base_url"] == "https://book.example.org" and o["pow"] is True


def test_approve_decline_cancel_through_the_api(client, fake):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        t = (await setup_owner(mode="manual"))["type"]
        et = service.type_of("erin", t["id"])
        await service.book(et, paris(mon, 9), name="A", email="a@example.org")
        await service.book(et, paris(mon, 10), name="B", email="b@example.org")
    asyncio.run(go())
    h = tok(fake, "erin")
    rows = client.get("/v1/booking/bookings?status=pending", headers=h).json()["bookings"]
    assert len(rows) == 2 and rows[0]["visitor_email"] == "a@example.org"
    a, b = rows
    assert client.post(f"/v1/booking/bookings/{a['id']}/approve", headers=h).json()["status"] == "confirmed"
    assert client.post(f"/v1/booking/bookings/{a['id']}/approve", headers=h).status_code == 409
    assert client.post(f"/v1/booking/bookings/{b['id']}/decline", json={"reason": "no"}, headers=h).json()["status"] == "declined"
    assert client.post(f"/v1/booking/bookings/{a['id']}/cancel", json={}, headers=h).json()["status"] == "cancelled"
    assert cal.deleted
    assert client.get("/v1/booking/bookings?status=nonsense", headers=h).status_code == 422
    assert client.post("/v1/booking/forget", json={"email": "a@example.org"}, headers=h).json() == {"erased": 1}
    assert store.one("SELECT COUNT(*) AS n FROM booking WHERE visitor_email IS NOT NULL")["n"] == 1


def test_the_gdpr_sweep_removes_a_persons_whole_booking_setup(fake, tmp_path, monkeypatch):
    FakeCalendar(fake)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BOOKING_STORE", str(tmp_path / "booking.sqlite"))
    mon = next_monday()

    async def go():
        await setup_owner("erin", handle="erin-demo")
        await service.book(service.type_by_slug("erin", "intro"), paris(mon, 9), name="V", email="v@example.org")
    asyncio.run(go())
    store.run("INSERT INTO profile(owner, handle, enabled, created) VALUES('cleo','cleo-demo',0,1)")
    out = erase.erase(["erin"], dry_run=False)
    assert out["stores"]["booking.sqlite"]["booking"] == 1 and out["stores"]["booking.sqlite"]["profile"] == 1
    for t in ("profile", "schedule", "event_type", "booking", "audit"):
        assert store.one(f"SELECT COUNT(*) AS n FROM {t} WHERE owner='erin'")["n"] == 0, t
    assert store.one("SELECT COUNT(*) AS n FROM profile WHERE owner='cleo'")["n"] == 1
    assert b"v@example.org" not in open(tmp_path / "booking.sqlite", "rb").read()


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_browsers_proof_of_work_solves_what_the_server_verifies(monkeypatch):
    """The JS SHA-256 with a midstate must agree with hashlib, for challenges of different lengths."""
    monkeypatch.setattr(antibot, "MIN_FILL_S", 0)
    monkeypatch.setenv("BOOKING_POW_BITS", "12")
    js = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assist", "booking", "static", "booking.js")
    runner = ("global.window = {}; global.document = { readyState: 'complete', getElementById: () => null, addEventListener() {} };"
              "global.Intl = Intl; require(process.argv[1]);"
              "const [c, b] = [process.argv[2], +process.argv[3]]; window.__bkSolve(c, b, n => { console.log(n); });")
    for scope in ("a/b", "erin-demo/intro", "a-much-longer-handle-name/an-even-longer-type-slug-for-the-padding-case"):
        ch = antibot.issue(scope)
        out = subprocess.run(["node", "-e", runner, js, ch["challenge"], str(ch["bits"])], capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr
        assert antibot.verify(ch["challenge"], int(out.stdout.strip()), scope) == "", scope
