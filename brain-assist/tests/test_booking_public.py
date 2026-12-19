# SPDX-License-Identifier: MPL-2.0
"""The public surface `/b/*` (SPEC 952.5, 952.6): host, uniform 404, headers, escaping, anti-bot, limits."""
import asyncio
import json
import time

import pytest

from assist.booking import antibot, busy, public, service, settings, store
from booking_fixtures import FakeCalendar, next_monday, paris, setup_owner

HOST = {"host": "book.example.org"}
XSS = '<script>alert(1)</script>"\'<img src=x onerror=alert(2)>'


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOKING_STORE", str(tmp_path / "booking.sqlite"))
    monkeypatch.setenv("BOOKING_PUBLIC_BASE_URL", "https://book.example.org")
    monkeypatch.setenv("BOOKING_POW_BITS", "8")
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setattr(antibot, "MIN_FILL_S", 0)
    busy.reset()
    service.reset()
    antibot.reset()
    yield
    busy.reset()
    service.reset()


@pytest.fixture
def world(fake, client):
    cal = FakeCalendar(fake)
    asyncio.run(setup_owner(location_text=XSS, description=XSS))
    asyncio.run(_more())
    return cal


async def _more():
    from assist.booking import manage
    await manage.create_type("erin", {"title": "Secret chat", "slug": "hidden-one", "visibility": "secret", "confirm_mode": "auto", "min_notice_min": 0})
    t = await manage.create_type("erin", {"title": "Old type", "slug": "old-type", "min_notice_min": 0})
    await manage.update_type("erin", t["id"], {"active": False})


def get(client, path, **kw):
    return client.get(path, headers={**HOST, **kw.pop("headers", {})}, **kw)


def post(client, path, **kw):
    return client.post(path, headers={**HOST, **kw.pop("headers", {})}, **kw)


def book_payload(client, mon, hh=9, **over):
    ch = get(client, "/b/api/erin-demo/intro/challenge").json()
    d = {"start": paris(mon, hh).strftime("%Y-%m-%dT%H:%M:%SZ"), "name": "Visitor One", "email": "visitor@example.org", "note": "",
         "answers": {}, "tz": "Europe/Paris", "lang": "en", "idem_key": f"k{hh}{time.time()}", "challenge": ch["challenge"],
         "counter": antibot.solve(ch["challenge"], ch["bits"]), "website": "", "invite": ""}
    d.update(over)
    return d


# ── where it answers ────────────────────────────────────────────────────────

def test_it_answers_only_on_the_public_host(world, client, monkeypatch):
    monkeypatch.setenv("BOOKING_PUBLIC_HOST", "book.example.org")
    assert get(client, "/b/erin-demo").status_code == 200
    assert client.get("/b/erin-demo", headers={"host": "assist.example.org"}).status_code == 404            # any other host
    assert client.get("/b/erin-demo", headers={"host": "BOOK.example.org:443"}).status_code == 200          # case and port are ignored
    monkeypatch.delenv("BOOKING_PUBLIC_HOST")
    monkeypatch.delenv("BOOKING_PUBLIC_BASE_URL")
    assert get(client, "/b/erin-demo").status_code == 404                                                     # nothing configured: closed
    monkeypatch.setenv("BOOKING_ALLOW_ANY_HOST", "1")
    assert get(client, "/b/erin-demo").status_code == 200                                                     # the dev switch


def test_on_the_public_host_nothing_else_exists(world, client, monkeypatch):
    monkeypatch.setenv("BOOKING_PUBLIC_HOST", "book.example.org")
    for path in ("/v1/booking/profile", "/v1/me", "/health", "/", "/docs", "/openapi.json", "/v1/internal/status", "/bx", "/v1/agenda/prefs"):
        r = client.get(path, headers=HOST)
        assert r.status_code == 404 and r.text == "Not found", path
    assert client.get("/health", headers={"host": "assist.example.org"}).status_code != 404                   # the rest of the app is untouched elsewhere


# ── the uniform «no» ────────────────────────────────────────────────────────

def test_every_not_found_looks_the_same(world, client):
    pages = ["/b/nobody", "/b/erin-demo/old-type", "/b/erin-demo/nope-nope", "/b/erin-demo/hidden-wrong-slug", "/b/i/" + "a" * 32,
             "/b/m/" + "b" * 32, "/b/m/short", "/b/ap", "/b/erin-demo/x"]
    seen = {(r.status_code, r.text) for r in (get(client, p) for p in pages)}
    assert len(seen) == 1 and next(iter(seen))[0] == 404
    api = ["/b/api/nobody/intro/slots", "/b/api/erin-demo/old-type/slots", "/b/api/erin-demo/zzz-nope/slots", "/b/api/erin-demo/old-type/challenge"]
    bodies = {(r.status_code, r.text) for r in (get(client, p) for p in api)}
    assert len(bodies) == 1 and next(iter(bodies))[0] == 404
    store.run("UPDATE profile SET enabled=0")
    assert get(client, "/b/erin-demo").text == next(iter(seen))[1]                                             # a disabled profile too


def test_secret_types_are_reachable_by_slug_but_never_listed(world, client):
    page = get(client, "/b/erin-demo").text
    assert "Intro call" in page and "Secret chat" not in page and "hidden-one" not in page and "Old type" not in page
    assert get(client, "/b/erin-demo/hidden-one").status_code == 200


# ── what the page is made of ────────────────────────────────────────────────

def test_headers_on_every_response(world, client):
    for path in ("/b/erin-demo", "/b/erin-demo/intro", "/b/nobody", "/b/api/erin-demo/intro/slots", "/b/static/booking.js", "/b/static/booking.css"):
        r = get(client, path)
        h = r.headers
        assert "script-src 'self'" in h["content-security-policy"] and "frame-ancestors 'none'" in h["content-security-policy"], path
        assert "default-src 'none'" in h["content-security-policy"] and "unsafe-inline" not in h["content-security-policy"]
        assert h["x-frame-options"] == "DENY" and h["referrer-policy"] == "no-referrer" and h["x-content-type-options"] == "nosniff"
        assert "noindex" in h["x-robots-tag"], path


def test_owner_text_is_escaped(world, client):
    from assist.booking import manage
    asyncio.run(manage.put_profile("erin", {"display_name": XSS[:70]}))
    asyncio.run(manage.update_type("erin", service.type_by_slug("erin", "intro")["id"], {"title": XSS[:70]}))
    for path in ("/b/erin-demo", "/b/erin-demo/intro"):
        t = get(client, path).text
        assert "<script>alert" not in t and "<img src=x" not in t and "&lt;script&gt;" in t, path


def test_the_page_loads_no_third_party_resource(world, client):
    t = get(client, "/b/erin-demo/intro").text
    import re
    urls = re.findall(r'(?:src|href)="([^"]+)"', t)
    assert urls and all(u.startswith("/b/") for u in urls), urls
    assert "innerHTML" not in get(client, "/b/static/booking.js").text


# ── slots ───────────────────────────────────────────────────────────────────

def test_the_slot_list_gives_start_times_and_nothing_else(world, client):
    mon = next_monday()
    world.busy(paris(mon, 10), paris(mon, 11))
    world.events[-1]["summary"] = "TOPSECRET dentist"
    r = get(client, f"/b/api/erin-demo/intro/slots?from={mon}&to={mon}")
    assert r.status_code == 200
    j = r.json()
    assert set(j) == {"slots", "owner_tz", "duration_min", "from", "to"} and j["owner_tz"] == "Europe/Paris"
    assert "TOPSECRET" not in r.text and "dentist" not in r.text and "Personal" not in r.text
    assert paris(mon, 9).strftime("%Y-%m-%dT%H:%M:%SZ") in j["slots"] and paris(mon, 10).strftime("%Y-%m-%dT%H:%M:%SZ") not in j["slots"]


def test_slot_windows_are_bounded_and_validated(world, client):
    mon = next_monday()
    assert get(client, f"/b/api/erin-demo/intro/slots?from={mon}&to={mon.replace(year=mon.year + 1)}").status_code == 422
    assert get(client, "/b/api/erin-demo/intro/slots?from=nonsense").status_code == 422
    assert get(client, f"/b/api/erin-demo/intro/slots?from={mon}&to=2000-01-01").status_code == 422


def test_an_unreadable_calendar_is_a_503_not_an_empty_week_of_free_time(world, client):
    world.calendar_errors = True
    busy.reset()
    r = get(client, "/b/api/erin-demo/intro/slots")
    assert r.status_code == 503 and r.json()["error"]["code"] == "booking.unavailable"


# ── booking over HTTP ───────────────────────────────────────────────────────

def test_the_whole_visitor_journey(world, client):
    mon = next_monday()
    r = post(client, "/b/api/erin-demo/intro/book", json=book_payload(client, mon, 9, name="Visitor One", note="my private note"))
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["ok"] and j["status"] == "confirmed" and j["manage_url"].startswith("/b/m/")
    page = get(client, j["manage_url"])
    assert page.status_code == 200 and "You are booked" in page.text and "Intro call" in page.text
    assert "my private note" not in page.text and "visitor@example.org" not in page.text           # not echoed
    ics = get(client, j["manage_url"] + "/event.ics")
    assert ics.status_code == 200 and ics.headers["content-type"].startswith("text/calendar") and "BEGIN:VEVENT" in ics.text
    assert "STATUS:CONFIRMED" in ics.text and "visitor@example.org" not in ics.text
    assert post(client, j["manage_url"] + "/cancel", follow_redirects=False).status_code == 303
    assert "Cancelled" in get(client, j["manage_url"]).text
    # a taken slot is a clean 409 with a code the page translates
    r2 = post(client, "/b/api/erin-demo/intro/book", json=book_payload(client, mon, 9, email="b@example.org"))
    assert r2.status_code == 200                                                                    # the cancelled slot is free again
    r3 = post(client, "/b/api/erin-demo/intro/book", json=book_payload(client, mon, 9, email="c@example.org"))
    assert r3.status_code == 409 and r3.json()["error"]["code"] == "booking.slot_taken"


def test_forget_erases_and_the_link_dies(world, client):
    mon = next_monday()
    j = post(client, "/b/api/erin-demo/intro/book", json=book_payload(client, mon)).json()
    r = post(client, j["manage_url"] + "/forget")
    assert r.status_code == 200 and "deleted" in r.text.lower()
    assert get(client, j["manage_url"]).status_code == 404
    assert store.one("SELECT visitor_email FROM booking")["visitor_email"] is None


def test_reschedule_over_http(world, client):
    mon = next_monday()
    j = post(client, "/b/api/erin-demo/intro/book", json=book_payload(client, mon)).json()
    tok = j["manage_url"].rsplit("/", 1)[1]
    r = post(client, f"/b/api/m/{tok}/reschedule", json={"start": paris(mon, 10).strftime("%Y-%m-%dT%H:%M:%SZ")})
    assert r.status_code == 200 and r.json()["ok"]
    r = post(client, f"/b/api/m/{tok}/reschedule", json={"start": paris(mon, 11).strftime("%Y-%m-%dT%H:%M:%SZ")})
    assert r.status_code == 409
    assert post(client, "/b/api/m/" + "c" * 32 + "/reschedule", json={"start": paris(mon, 11).strftime("%Y-%m-%dT%H:%M:%SZ")}).status_code == 404


def test_an_invite_is_required_to_be_real_and_is_spent(world, client):
    from assist.booking import manage
    mon = next_monday()
    tid = service.type_by_slug("erin", "hidden-one")["id"]
    inv = manage.create_invite("erin", tid, "x", 7, 1)
    page = get(client, f"/b/i/{inv['token']}")
    assert page.status_code == 200 and "Secret chat" in page.text
    ch = get(client, "/b/api/erin-demo/hidden-one/challenge").json()
    pay = {"start": paris(mon, 9).strftime("%Y-%m-%dT%H:%M:%SZ"), "name": "V", "email": "v@example.org", "challenge": ch["challenge"],
           "counter": antibot.solve(ch["challenge"], ch["bits"]), "invite": "f" * 32, "idem_key": "i1"}
    assert post(client, "/b/api/erin-demo/hidden-one/book", json=pay).status_code == 404                  # a made-up invite
    ch = get(client, "/b/api/erin-demo/hidden-one/challenge").json()
    pay.update(challenge=ch["challenge"], counter=antibot.solve(ch["challenge"], ch["bits"]), invite=inv["token"], idem_key="i2")
    assert post(client, "/b/api/erin-demo/hidden-one/book", json=pay).status_code == 200
    assert get(client, f"/b/i/{inv['token']}").status_code == 404                                           # spent: the link now looks dead


# ── anti-bot ────────────────────────────────────────────────────────────────

def test_the_honeypot_answers_like_a_success_and_stores_nothing(world, client):
    mon = next_monday()
    r = post(client, "/b/api/erin-demo/intro/book", json=book_payload(client, mon, website="http://spam.example"))
    assert r.status_code == 200 and r.json()["ok"] and r.json()["manage_url"].startswith("/b/m/")
    assert store.one("SELECT COUNT(*) AS n FROM booking")["n"] == 0 and world.writes == []
    assert get(client, r.json()["manage_url"]).status_code == 404


@pytest.mark.parametrize("break_it", ["none", "forged", "replayed", "unsolved", "other_page", "malformed", "too_fast"])
def test_a_bad_challenge_books_nothing(world, client, monkeypatch, break_it):
    mon = next_monday()
    pay = book_payload(client, mon)
    if break_it == "none":
        pay["challenge"] = ""
    elif break_it == "forged":
        pay["challenge"] = pay["challenge"][:-4] + "0000"
    elif break_it == "unsolved":
        pay["counter"] = "not-a-number"
        pay["counter"] = 0 if antibot.solve(pay["challenge"], 8) != 0 else 1
    elif break_it == "other_page":
        pay = book_payload(client, mon)
        ch = get(client, "/b/api/erin-demo/hidden-one/challenge").json()
        pay.update(challenge=ch["challenge"], counter=antibot.solve(ch["challenge"], ch["bits"]))
    elif break_it == "malformed":
        pay["challenge"] = "x.y"
    elif break_it == "too_fast":
        monkeypatch.setattr(antibot, "MIN_FILL_S", 3600)
    elif break_it == "replayed":
        assert post(client, "/b/api/erin-demo/intro/book", json=pay).status_code == 200
        pay["idem_key"] = "another"
    r = post(client, "/b/api/erin-demo/intro/book", json=pay)
    assert r.status_code == 400 and r.json()["error"]["code"] == "booking.challenge"
    assert store.one("SELECT COUNT(*) AS n FROM booking")["n"] == (1 if break_it == "replayed" else 0)


def test_proof_of_work_can_be_off_but_the_rest_stays(world, client, monkeypatch):
    monkeypatch.setenv("BOOKING_POW", "0")
    ch = get(client, "/b/api/erin-demo/intro/challenge").json()
    assert ch["bits"] == 0
    mon = next_monday()
    r = post(client, "/b/api/erin-demo/intro/book", json=book_payload(client, mon))
    assert r.status_code == 200


def test_per_address_write_limit(world, client, monkeypatch):
    monkeypatch.setenv("BOOKING_RATE_WRITE_PER_10MIN", "3")
    mon = next_monday()
    codes = [post(client, "/b/api/erin-demo/intro/book", json={"start": "x"}).status_code for _ in range(5)]
    assert codes[:3] == [400, 400, 400] or codes[:3] == [422, 422, 422] or all(c < 429 for c in codes[:3])
    r = post(client, "/b/api/erin-demo/intro/book", json={"start": "x"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1 and r.json()["error"]["code"] == "booking.rate_limited"


def test_per_owner_ceiling_holds_whatever_the_address(world, client, monkeypatch):
    monkeypatch.setenv("BOOKING_RATE_WRITE_PER_10MIN", "1000")
    monkeypatch.setenv("BOOKING_RATE_WRITE_OWNER_PER_10MIN", "4")
    last = None
    for i in range(6):
        last = post(client, "/b/api/erin-demo/intro/book", json={"start": "x"}, headers={"x-forwarded-for": f"198.51.100.{i}"})
    assert last.status_code == 429                                                                          # spoofed addresses do not escape it


def test_read_limit(world, client, monkeypatch):
    monkeypatch.setenv("BOOKING_RATE_READ_PER_MIN", "3")
    codes = [get(client, "/b/erin-demo").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]


def test_oversized_and_wrong_bodies(world, client):
    r = post(client, "/b/api/erin-demo/intro/book", content=b"x" * 40000, headers={"content-type": "application/json"})
    assert r.status_code in (413, 422)
    r = post(client, "/b/api/erin-demo/intro/book", content=b"name=x", headers={"content-type": "application/x-www-form-urlencoded"})
    assert r.status_code == 422
    r = post(client, "/b/api/erin-demo/intro/book", content=b"[1,2]", headers={"content-type": "application/json"})
    assert r.status_code == 422


# ── the client address ──────────────────────────────────────────────────────

class Req:
    def __init__(self, peer, **headers):
        self.client = type("C", (), {"host": peer})()
        self.headers = {k.replace("_", "-"): v for k, v in headers.items()}


def test_cf_connecting_ip_is_believed_only_when_configured_and_from_a_trusted_peer(monkeypatch):
    monkeypatch.setenv("ASSIST_TRUSTED_PROXIES", "10.0.0.0/8")
    spoof = Req("203.0.113.9", cf_connecting_ip="198.51.100.77")
    assert antibot.client_ip(spoof) == "203.0.113.9"                               # not configured: ignored
    monkeypatch.setenv("BOOKING_TRUST_CF_CONNECTING_IP", "1")
    assert antibot.client_ip(spoof) == "203.0.113.9"                               # configured but the peer is not the proxy: ignored
    tunnel = Req("10.1.2.3", cf_connecting_ip="198.51.100.77")
    assert antibot.client_ip(tunnel) == "198.51.100.77"                            # trusted peer + configured: believed
    assert antibot.client_ip(Req("10.1.2.3", cf_connecting_ip="not-an-ip")) == "10.1.2.3"
    assert antibot.client_ip(Req("10.1.2.3", cf_connecting_ip="198.51.100.77, 1.2.3.4")) == "10.1.2.3"
    monkeypatch.setenv("ASSIST_TRUSTED_PROXIES", "")
    assert antibot.client_ip(tunnel) == "10.1.2.3"                                 # no trusted proxy configured: never


def test_the_limiter_is_a_sliding_window_and_bounded():
    lim = antibot.Limiter(max_keys=3)
    assert [lim.hit("a", "k", 2, 10, now=t) for t in (0, 1)] == [None, None]
    assert lim.hit("a", "k", 2, 10, now=2) == 8                                    # refused, told how long
    assert lim.hit("a", "k", 2, 10, now=11) is None                                # the first hit aged out
    for k in "abcdef":
        lim.hit("z", k, 1, 10, now=0)
    assert len(lim._d) == 3


def test_the_challenge_checks_in_isolation(monkeypatch):
    c = antibot.issue("erin-demo/intro", now=1000)
    assert antibot.verify(c["challenge"], 0, "erin-demo/intro", now=1000.5) in ("too_fast", "unsolved") or c["bits"] == 0
    n = antibot.solve(c["challenge"], c["bits"])
    monkeypatch.setattr(antibot, "MIN_FILL_S", 3)
    assert antibot.verify(c["challenge"], n, "erin-demo/intro", now=1001) == "too_fast"
    assert antibot.verify(c["challenge"], n, "erin-demo/intro", now=1000 + antibot.CHALLENGE_TTL_S + 5) == "expired"
    assert antibot.verify(c["challenge"], n, "erin-demo/other", now=1010) == "wrong_page"
    assert antibot.verify(c["challenge"], n, "erin-demo/intro", now=1010) == ""
    assert antibot.verify(c["challenge"], n, "erin-demo/intro", now=1011) == "replayed"


def test_a_websocket_on_the_public_host_goes_nowhere(monkeypatch):
    monkeypatch.setenv("BOOKING_PUBLIC_HOST", "book.example.org")
    reached, sent = [], []

    async def inner(scope, receive, send):
        reached.append(scope["type"])

    async def drive(scope):
        queue = [{"type": "websocket.connect"}]

        async def receive():
            return queue.pop(0)

        async def send(msg):
            sent.append(msg)
        await public.HostGuard(inner)(scope, receive, send)

    asyncio.run(drive({"type": "websocket", "path": "/v1/assist/ws", "headers": [(b"host", b"book.example.org")]}))
    assert reached == [] and sent == [{"type": "websocket.close", "code": 1008}]                    # never reaches the app
    asyncio.run(drive({"type": "websocket", "path": "/v1/assist/ws", "headers": [(b"host", b"assist.example.org")]}))
    asyncio.run(drive({"type": "lifespan", "headers": []}))
    assert reached == ["websocket", "lifespan"]                                                       # other hosts and the lifespan are untouched
