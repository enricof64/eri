# SPDX-License-Identifier: MPL-2.0
"""The mirror engine against a FAKE Google (events API with sync tokens, pagination, 410,
429/403 rate limits) and a FAKE Nextcloud (CalDAV that normalises what it stores)."""
import asyncio
import hashlib
import logging
import re
from urllib.parse import unquote

import httpx
import pytest

pytest.importorskip("icalendar")

from brain_api import google_api as gapi  # noqa: E402
from brain_api import google_dav as gdav  # noqa: E402
from brain_api import google_ics as gics  # noqa: E402
from brain_api import google_sync as gsync  # noqa: E402

RT = "1//refresh-secret-token-ZZZ"
ACCESS = "ya29.access-secret"
NOW = [1_800_000_000.0]


def run(coro):
    return asyncio.run(coro)


# ── fake Google events API ───────────────────────────────────────────────────

class FakeCal:
    """One calendar's change log. `events` = current state; `log` = [(seq, event)]."""

    def __init__(self, page=2):
        self.events, self.log, self.page = {}, [], page
        self.expired, self.fail = set(), None             # fail: (status, reason) once

    def change(self, ev):
        self.events[ev["id"]] = ev
        self.log.append(ev)

    def delete(self, eid):
        old = self.events.pop(eid, None)
        self.log.append({"id": eid, "status": "cancelled", **({"recurringEventId": old["recurringEventId"],
                                                               "originalStartTime": old.get("originalStartTime")}
                                                              if old and old.get("recurringEventId") else {})})


class FakeGoogle:
    def __init__(self):
        self.cals = {}
        self.calls = []
        self.refresh_error = None
        self.rate = 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url.startswith(gapi.TOKEN_URL):
            if self.refresh_error:
                return httpx.Response(400, json={"error": self.refresh_error})
            return httpx.Response(200, json={"access_token": ACCESS, "expires_in": 3500})
        m = re.match(r".*/calendar/v3/calendars/([^/]+)/events", req.url.path)
        assert m, url
        gid = unquote(m.group(1))
        q = dict(req.url.params)
        self.calls.append((gid, q))
        cal = self.cals[gid]
        if cal.fail:
            st, reason = cal.fail
            cal.fail = None if st == 429 or reason == "rateLimitExceeded" else cal.fail
            body = {"error": {"errors": [{"reason": reason}]}}
            return httpx.Response(st, json=body)
        if q.get("syncToken") in cal.expired:
            return httpx.Response(410, json={"error": {"errors": [{"reason": "fullSyncRequired"}]}})
        tok = q.get("syncToken")
        if tok:
            source = cal.log[int(tok[2:]):]
        else:
            source = list(cal.events.values())
        start = int(q.get("pageToken") or 0)
        chunk = source[start:start + cal.page]
        body = {"items": chunk}
        if start + cal.page < len(source):
            body["nextPageToken"] = str(start + cal.page)
        else:
            body["nextSyncToken"] = f"st{len(cal.log)}"
        return httpx.Response(200, json=body)


# ── fake Nextcloud ───────────────────────────────────────────────────────────

class FakeNC:
    """CalDAV for several people: calendars[(user)][slug] = {"name", "objs": {fn: (text, etag)}}."""

    def __init__(self):
        self.cal, self.puts, self.deletes, self.n = {}, [], [], 0

    def dav(self, user):
        nc = self

        class D:
            async def aclose(self_): ...

            def _c(self_, slug):
                if not gdav.SLUG_RX.match(slug):
                    raise gdav.DavError("dav.bad_slug")
                return nc.cal.get((user, slug))

            async def exists(self_, slug):
                return self_._c(slug) is not None

            async def create(self_, slug, name):
                self_._c(slug)
                nc.cal[(user, slug)] = {"name": name, "objs": {}}

            async def rename(self_, slug, name):
                self_._c(slug)["name"] = name

            async def put(self_, slug, fn, ics):
                c = self_._c(slug)
                if c is None:
                    raise gdav.DavError("dav.calendar_missing", 404)
                if nc.fail_put:
                    nc.fail_put -= 1
                    raise gdav.DavError("dav.put", 500)
                nc.n += 1
                c["objs"][fn] = (ics.replace("\r\n", "\n"), f"e{nc.n}")      # normalised, new ETag
                nc.puts.append((user, slug, fn))

            async def delete(self_, slug, fn=""):
                self_._c(slug)
                if fn:
                    nc.cal[(user, slug)]["objs"].pop(fn, None)
                else:
                    nc.cal.pop((user, slug), None)
                nc.deletes.append((user, slug, fn))

            async def etags(self_, slug):
                c = self_._c(slug)
                if c is None:
                    raise gdav.DavError("dav.calendar_missing", 404)
                return {fn: et for fn, (_t, et) in c["objs"].items()}
        return D()

    fail_put = 0


# ── in-memory store with google_store semantics ──────────────────────────────

class Store:
    def __init__(self):
        self.accounts, self.cals, self.events, self.pushed = {}, {}, {}, {}
        self.notified, self.finished = [], []

    def add(self, user, acc, gid, selected=True):
        self.accounts.setdefault(acc, {"id": acc, "user_id": user, "sub": acc, "needs_reauth": False,
                                       "reauth_reason": "", "reauth_notified": False, "secrets": {}})
        row = {"user_id": user, "account_id": acc, "gcal_id": gid, "summary": gid, "nc_name": "Work",
               "nc_href": "", "sync_token": "", "removing": False, "last_reconcile": None, "fail_count": 0,
               "nc_applied": "", "sync_requested": False, "selected": selected, "last_error": "",
               "event_count": 0, "delay": 0}
        self.cals[(acc, gid)] = row
        return row

    def row(self, acc, gid):
        return self.cals[(acc, gid)]

    def account(self, user, acc):
        a = self.accounts.get(acc)
        return dict(a) if a and a["user_id"] == user else None

    def set_reauth(self, user, acc, reason):
        a = self.accounts[acc]
        first = not a["needs_reauth"]
        a.update(needs_reauth=True, reauth_reason=reason)
        return first and not a["reauth_notified"]

    def mark_notified(self, acc):
        self.accounts[acc]["reauth_notified"] = True

    def finish_calendar(self, row, *, error, delay_s, sync_token=None, event_count=None, ok=False,
                        reconcile="keep", applied_name=None):
        r = self.cals[(row["account_id"], row["gcal_id"])]
        r["last_error"], r["delay"] = error, delay_s
        r["fail_count"] = 0 if ok else r["fail_count"] + 1
        if sync_token is not None:
            r["sync_token"] = sync_token
        if event_count is not None:
            r["event_count"] = event_count
        if reconcile == "now":
            r["last_reconcile"] = NOW[0]
        elif reconcile == "clear":
            r["last_reconcile"] = None
        if applied_name is not None:
            r["nc_applied"] = applied_name
        self.finished.append((row["gcal_id"], error))

    def delete_calendar_rows(self, row):
        self.cals.pop((row["account_id"], row["gcal_id"]), None)

    def set_nc_slug(self, row, slug):
        self.cals[(row["account_id"], row["gcal_id"])]["nc_href"] = slug

    def delete_pushed(self, acc, gid, sid=""):
        for k in [k for k in self.pushed if k[:2] == (acc, gid) and (not sid or k[2] == sid)]:
            del self.pushed[k]

    def all_series(self, acc, gid):
        return {v["sid"] for k, v in self.events.items() if k[:2] == (acc, gid)}

    def apply_events(self, acc, gid, items, full, series_of):
        dirty = set()
        if full:
            dirty |= self.all_series(acc, gid)
            for k in [k for k in self.events if k[:2] == (acc, gid)]:
                del self.events[k]
        for it in items:
            sid = series_of(it)
            dirty.add(sid)
            if it.get("status") == "cancelled" and not it.get("recurringEventId"):
                self.events.pop((acc, gid, it["id"]), None)
            else:
                self.events[(acc, gid, it["id"])] = {"sid": sid, "data": it}
        return dirty

    def series_events(self, acc, gid, sid):
        return [v["data"] for k, v in self.events.items() if k[:2] == (acc, gid) and v["sid"] == sid]

    def count_series_events(self, acc, gid):
        return len(self.all_series(acc, gid))

    def pushed_map(self, acc, gid):
        return {k[2]: dict(v) for k, v in self.pushed.items() if k[:2] == (acc, gid)}

    def upsert_pushed(self, acc, gid, sid, fn, etag, h):
        self.pushed[(acc, gid, sid)] = {"filename": fn, "etag": etag, "hash": h}

    def set_etags(self, acc, gid, etags):
        for k, v in self.pushed.items():
            if k[:2] == (acc, gid) and v["filename"] in etags:
                v["etag"] = etags[v["filename"]]


def ev(eid, summary="Meet", day="2026-11-20", **kw):
    d = {"id": eid, "iCalUID": f"{eid}@google.com", "status": "confirmed", "summary": summary,
         "updated": "2026-11-01T10:00:00.000Z",
         "start": {"dateTime": f"{day}T10:00:00+01:00", "timeZone": "Europe/Rome"},
         "end": {"dateTime": f"{day}T11:00:00+01:00", "timeZone": "Europe/Rome"}}
    d.update(kw)
    return d


@pytest.fixture
def world(monkeypatch):
    g, nc, st = FakeGoogle(), FakeNC(), Store()
    monkeypatch.setattr(gapi, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(g.handler)))
    gapi._ACCESS.clear()

    async def nosleep(_s):
        return None
    monkeypatch.setattr(gapi.asyncio, "sleep", nosleep)
    notes = []

    async def dav_for(user):
        if user == "nobody":
            raise gsync.NoNextcloud()
        return nc.dav(user)

    async def notify(user, title, body):
        notes.append((user, title, body))

    eng = gsync.Engine(st, dav_for, lambda acc: RT, notify, now=lambda: NOW[0])
    return type("W", (), {"g": g, "nc": nc, "st": st, "eng": eng, "notes": notes})


def sync(w, row):
    r = w.st.row(row["account_id"], row["gcal_id"])
    return run(w.eng.run_one(dict(r)))


def objs(w, user, row):
    return w.nc.cal[(user, row["nc_href"])]["objs"]


# ── tests ────────────────────────────────────────────────────────────────────

def test_full_sync_creates_labelled_calendar_and_pushes_everything(world):
    cal = world.g.cals["bob@x"] = FakeCal()
    for i in range(5):                                    # 5 events, page size 2 -> pagination
        cal.change(ev(f"e{i}", day=f"2026-11-{20 + i}"))
    row = world.st.add("bob", "gabcdef012345", "bob@x")
    assert sync(world, row) == "ok"
    r = world.st.row("gabcdef012345", "bob@x")
    assert r["sync_token"] == "st5" and r["event_count"] == 5 and r["last_error"] == ""
    c = world.nc.cal[("bob", r["nc_href"])]
    assert r["nc_href"].startswith("google-gabcdef012345-") and c["name"] == "Google – Work"
    assert len(c["objs"]) == 5 and all(p["etag"] for p in world.st.pushed.values())
    assert sum(1 for q in world.g.calls if "pageToken" in q[1]) == 2          # followed the pages


def test_second_run_is_idempotent_zero_writes(world):
    cal = world.g.cals["c"] = FakeCal()
    cal.change(ev("a"))
    row = world.st.add("bob", "g0000000000a1", "c")
    sync(world, row)
    puts, dels = len(world.nc.puts), len(world.nc.deletes)
    sync(world, row)
    assert (len(world.nc.puts), len(world.nc.deletes)) == (puts, dels)


def test_incremental_create_update_delete_touch_only_what_changed(world):
    cal = world.g.cals["c"] = FakeCal(page=10)
    cal.change(ev("a")), cal.change(ev("b"))
    row = world.st.add("bob", "g0000000000a2", "c")
    sync(world, row)
    world.nc.puts.clear(), world.nc.deletes.clear()
    cal.change(ev("a", summary="Renamed")), cal.change(ev("c")), cal.delete("b")
    assert sync(world, row) == "ok"
    names = {fn for _u, _s, fn in world.nc.puts}
    assert names == {gics.filename_for("a"), gics.filename_for("c")}
    assert [fn for _u, _s, fn in world.nc.deletes] == [gics.filename_for("b")]
    texts = " ".join(t for t, _ in objs(world, "bob", row).values())
    assert "Renamed" in texts and "SUMMARY:Meet" in texts
    assert gics.filename_for("b") not in objs(world, "bob", row)


def test_recurring_exception_only_change_rebuilds_the_whole_series(world):
    cal = world.g.cals["c"] = FakeCal(page=10)
    cal.change(ev("r", recurrence=["RRULE:FREQ=WEEKLY;BYDAY=FR"]))
    row = world.st.add("bob", "g0000000000a3", "c")
    sync(world, row)
    cal.change(ev("r_20261127", recurringEventId="r", summary="Moved",
                  originalStartTime={"dateTime": "2026-11-27T10:00:00+01:00", "timeZone": "Europe/Rome"}))
    cal.change({"id": "r_20261204", "status": "cancelled", "recurringEventId": "r",
                "originalStartTime": {"dateTime": "2026-12-04T10:00:00+01:00", "timeZone": "Europe/Rome"}})
    sync(world, row)
    assert len(objs(world, "bob", row)) == 1                  # ONE resource for the series
    text = next(iter(objs(world, "bob", row).values()))[0]
    assert text.count("BEGIN:VEVENT") == 2 and "RECURRENCE-ID" in text and "EXDATE" in text and "RRULE" in text
    assert "ATTENDEE" not in text and "ORGANIZER" not in text


def test_410_gone_resets_to_full_sync_and_drops_vanished_events(world):
    cal = world.g.cals["c"] = FakeCal(page=10)
    cal.change(ev("a")), cal.change(ev("b"))
    row = world.st.add("bob", "g0000000000a4", "c")
    sync(world, row)
    old = world.st.row("g0000000000a4", "c")["sync_token"]
    cal.expired.add(old)
    cal.events.pop("b")                                       # Google forgot it without telling us
    assert sync(world, row) == "ok"
    assert set(objs(world, "bob", row)) == {gics.filename_for("a")}
    assert any("syncToken" not in q for _g, q in world.g.calls[2:])


def test_reconcile_reverts_edits_deletes_strangers_restores_missing(world):
    cal = world.g.cals["c"] = FakeCal(page=10)
    cal.change(ev("a")), cal.change(ev("b"))
    row = world.st.add("bob", "g0000000000a5", "c")
    sync(world, row)
    o = objs(world, "bob", row)
    fa, fb = gics.filename_for("a"), gics.filename_for("b")
    good = o[fa][0]
    o[fa] = ("EDITED BY A HUMAN", "eX")                       # edited in Nextcloud
    del o[fb]                                                 # deleted in Nextcloud
    o["stranger.ics"] = ("BEGIN:VCALENDAR", "eS")             # something that is not ours
    world.st.row("g0000000000a5", "c")["last_reconcile"] = None
    assert sync(world, row) == "ok"
    o = objs(world, "bob", row)
    assert o[fa][0] == good and fb in o and "stranger.ics" not in o


def test_calendar_deleted_in_nextcloud_is_recreated_and_refilled(world):
    cal = world.g.cals["c"] = FakeCal(page=10)
    cal.change(ev("a"))
    row = world.st.add("bob", "g0000000000a6", "c")
    sync(world, row)
    del world.nc.cal[("bob", world.st.row("g0000000000a6", "c")["nc_href"])]
    assert sync(world, row) == "ok"
    assert len(objs(world, "bob", row)) == 1


def test_transient_put_failure_is_healed_in_the_same_run(world):
    cal = world.g.cals["c"] = FakeCal(page=10)
    cal.change(ev("a")), cal.change(ev("b"))
    row = world.st.add("bob", "g0000000000a7", "c")
    world.nc.fail_put = 1                                     # one PUT fails, the reconcile retry works
    assert sync(world, row) == "ok"
    assert len(objs(world, "bob", row)) == 2


def test_persistent_put_failure_is_reported_then_retried_next_cycle(world):
    cal = world.g.cals["c"] = FakeCal(page=10)
    cal.change(ev("a")), cal.change(ev("b"))
    row = world.st.add("bob", "g0000000000a7", "c")
    world.nc.fail_put = 4                                     # both events, first attempt and retry
    assert sync(world, row) == "dav.partial"
    assert world.st.row("g0000000000a7", "c")["last_error"] == "dav.partial"
    assert sync(world, row) == "ok" and len(objs(world, "bob", row)) == 2


def test_crash_mid_run_resumes_without_losing_changes(world, monkeypatch):
    cal = world.g.cals["c"] = FakeCal(page=10)
    cal.change(ev("a"))
    row = world.st.add("bob", "g0000000000a8", "c")
    real = world.st.apply_events

    def boom(*a, **k):
        real(*a, **k)
        raise RuntimeError("process died")
    monkeypatch.setattr(world.st, "apply_events", boom)
    assert sync(world, row) == "internal"
    assert world.st.row("g0000000000a8", "c")["sync_token"] == ""      # token saved only at the end
    monkeypatch.setattr(world.st, "apply_events", real)
    assert sync(world, row) == "ok" and len(objs(world, "bob", row)) == 1


def test_revoked_token_marks_needs_reauth_notifies_once_and_isolates(world):
    world.g.cals["c1"], world.g.cals["c2"] = FakeCal(), FakeCal()
    world.g.cals["c1"].change(ev("a")), world.g.cals["c2"].change(ev("b"))
    r1 = world.st.add("bob", "g0000000000b1", "c1")
    r2 = world.st.add("alice", "g0000000000b2", "c2")
    gapi._ACCESS.clear()
    world.g.refresh_error = "invalid_grant"
    assert sync(world, r1) == "google.needs_reauth"
    assert world.st.accounts["g0000000000b1"]["needs_reauth"] and len(world.notes) == 1
    assert world.notes[0][0] == "bob"
    assert sync(world, r1) == "google.needs_reauth"           # still not notified twice
    assert len(world.notes) == 1
    world.g.refresh_error = None
    assert sync(world, r2) == "ok"                            # another person is unaffected
    assert not world.st.accounts["g0000000000b2"]["needs_reauth"]


def test_rate_limits_back_off_and_do_not_fail_the_run(world):
    cal = world.g.cals["c"] = FakeCal(page=10)
    cal.change(ev("a"))
    row = world.st.add("bob", "g0000000000c1", "c")
    cal.fail = (403, "rateLimitExceeded")                     # retried inside api_get, then fine
    assert sync(world, row) == "ok"
    cal.fail = (429, "rateLimitExceeded")
    cal.change(ev("z"))
    assert sync(world, row) == "ok"


def test_persistent_rate_limit_is_scheduled_not_an_error_loop(world, monkeypatch):
    cal = world.g.cals["c"] = FakeCal(page=10)
    row = world.st.add("bob", "g0000000000c2", "c")

    def always(_req):
        return httpx.Response(429, headers={"Retry-After": "300"}, json={})
    monkeypatch.setattr(gapi, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"access_token": ACCESS, "expires_in": 3500}) if str(r.url).startswith(gapi.TOKEN_URL) else always(r))))
    gapi._ACCESS.clear()
    assert sync(world, row) == "google.rate_limited"
    assert world.st.row("g0000000000c2", "c")["delay"] >= 300 and cal is not None


def test_real_forbidden_is_a_plain_error_for_that_calendar_only(world):
    world.g.cals["ro"], world.g.cals["ok"] = FakeCal(), FakeCal()
    world.g.cals["ok"].change(ev("a"))
    world.g.cals["ro"].fail = (403, "forbidden")
    r1 = world.st.add("bob", "g0000000000d1", "ro")
    r2 = world.st.add("bob", "g0000000000d1", "ok")
    assert sync(world, r1) == "google.forbidden"
    assert sync(world, r2) == "ok"
    assert not world.st.accounts["g0000000000d1"]["needs_reauth"]


def test_no_nextcloud_is_a_clear_state(world):
    world.g.cals["c"] = FakeCal()
    row = world.st.add("nobody", "g0000000000e1", "c")
    assert sync(world, row) == "nextcloud.not_linked"


def test_each_person_lands_in_their_own_nextcloud(world):
    world.g.cals["a"], world.g.cals["b"] = FakeCal(), FakeCal()
    world.g.cals["a"].change(ev("a1")), world.g.cals["b"].change(ev("b1"))
    ra, rb = world.st.add("alice", "g0000000000f1", "a"), world.st.add("bob", "g0000000000f2", "b")
    sync(world, ra), sync(world, rb)
    assert {u for (u, _s) in world.nc.cal} == {"alice", "bob"}
    assert all(u == "alice" for (u, s, _f) in world.nc.puts if s == world.st.row("g0000000000f1", "a")["nc_href"])


def test_removal_deletes_only_the_calendar_we_created(world):
    world.g.cals["c"] = FakeCal()
    world.g.cals["c"].change(ev("a"))
    row = world.st.add("bob", "g0000000000a9", "c")
    sync(world, row)
    slug = world.st.row("g0000000000a9", "c")["nc_href"]
    world.nc.cal[("bob", "google-g999999999999-deadbeef")] = {"name": "Someone else's", "objs": {}}
    world.st.row("g0000000000a9", "c")["removing"] = True
    assert sync(world, row) == "removed"
    assert ("bob", slug) not in world.nc.cal and ("bob", "google-g999999999999-deadbeef") in world.nc.cal
    assert ("g0000000000a9", "c") not in world.st.cals


def test_removal_never_deletes_a_calendar_without_our_slug(world):
    world.g.cals["c"] = FakeCal()
    row = world.st.add("bob", "g0000000000aa", "c")
    row["removing"], row["nc_href"] = True, "personal"       # a tampered / foreign value
    world.nc.cal[("bob", "personal")] = {"name": "Personal", "objs": {}}
    assert sync(world, row) == "dav.bad_slug"
    assert ("bob", "personal") in world.nc.cal


def test_dav_url_rejects_foreign_slugs():
    d = gdav.Dav("https://nc.example.test/remote.php/dav/calendars/bob/", "bob", "pw")
    for bad in ("personal", "../x", "google-evil", "google-g0000000000aa-ZZZZZZZZ"):
        with pytest.raises(gdav.DavError):
            d.url(bad)
    assert d.url("google-g0000000000aa-deadbeef", "g-1.ics").endswith("/google-g0000000000aa-deadbeef/g-1.ics")


def test_no_secret_in_logs(world, caplog):
    caplog.set_level(logging.DEBUG)
    cal = world.g.cals["c"] = FakeCal(page=10)
    cal.change(ev("a"))
    row = world.st.add("bob", "g0000000000ab", "c")
    sync(world, row)
    world.g.refresh_error = "invalid_grant"
    gapi._ACCESS.clear()
    sync(world, row)
    blob = "\n".join(r.getMessage() for r in caplog.records)
    assert RT not in blob and ACCESS not in blob


def test_event_count_and_status_fields_for_the_ui(world):
    cal = world.g.cals["c"] = FakeCal(page=10)
    cal.change(ev("a")), cal.change(ev("b"))
    row = world.st.add("bob", "g0000000000ac", "c")
    sync(world, row)
    r = world.st.row("g0000000000ac", "c")
    assert r["event_count"] == 2 and r["delay"] == gsync.INTERVAL_S and r["fail_count"] == 0


def test_backoff_grows_and_is_capped():
    assert gsync.backoff(0) < gsync.backoff(2) <= gsync.backoff(9) == gsync.MAX_BACKOFF_S


def test_slug_is_deterministic_and_safe():
    s = gsync.slug_for("g0000000000ad", "someone@example.test")
    assert gdav.SLUG_RX.match(s) and s == gsync.slug_for("g0000000000ad", "someone@example.test")
    assert hashlib.sha256(b"x")             # (keeps the import used)


# ── worker wiring ────────────────────────────────────────────────────────────

def test_worker_is_opt_in(monkeypatch):
    from brain_api import google_worker as gw
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID", raising=False)
    assert gw.start() is False
    monkeypatch.setenv("GOOGLE_SYNC", "0")
    assert gw.start() is False


def _nc_env(monkeypatch, rows, owner="alice", shared="family", env=("https://family.example.test", "family", "env-pw")):
    from brain_api import google_worker as gw
    monkeypatch.setattr(gw, "service_config", lambda u, s: rows.get((u, s), {}))
    monkeypatch.setattr(gw, "NC_URL", env[0])
    monkeypatch.setattr(gw, "NC_USER", env[1])
    monkeypatch.setattr(gw, "NC_PASS", env[2])
    monkeypatch.setattr(gw, "CALDAV_OWNER", owner)
    monkeypatch.setattr(gw, "SHARED_SCOPE", shared)
    return gw


def test_worker_uses_only_the_persons_own_nextcloud(monkeypatch):
    rows = {("bob", "nextcloud"): {"url": "https://nc.example.test", "user": "bob", "password": "pw"}}
    gw = _nc_env(monkeypatch, rows)
    dav = run(gw._dav_for("bob"))
    assert dav.home == "https://nc.example.test/remote.php/dav/calendars/bob/"
    with pytest.raises(gsync.NoNextcloud):                  # carol has nothing: the env account is NOT hers
        run(gw._dav_for("carol"))
    assert run(gw._dav_for("alice")).home.startswith("https://family.example.test/")   # the legacy owner's own


def test_the_shared_household_account_is_refused(monkeypatch):
    same = {"url": "https://family.example.test/", "user": "family", "password": "x"}
    # a person whose nextcloud row IS the environment account (the ingest files it under the shared scope)
    gw = _nc_env(monkeypatch, {("bob", "nextcloud"): same})
    with pytest.raises(gsync.SharedNextcloud):
        run(gw._dav_for("bob"))
    # flagged shared in the connection
    gw = _nc_env(monkeypatch, {("bob", "nextcloud"): {"url": "https://n.example.test", "user": "b", "password": "p",
                                                      "shared_account": "true"}})
    with pytest.raises(gsync.SharedNextcloud):
        run(gw._dav_for("bob"))
    # listed in NC_SHARED_ACCOUNTS
    gw = _nc_env(monkeypatch, {("bob", "nextcloud"): {"url": "https://n.example.test", "user": "b", "password": "p"}})
    monkeypatch.setenv("NC_SHARED_ACCOUNTS", "bob, eve")
    with pytest.raises(gsync.SharedNextcloud):
        run(gw._dav_for("bob"))
    monkeypatch.delenv("NC_SHARED_ACCOUNTS")
    # the legacy owner when CALDAV_OWNER is the shared scope itself: the env account is shared, not theirs
    gw = _nc_env(monkeypatch, {}, owner="family")
    with pytest.raises(gsync.NoNextcloud):
        run(gw._dav_for("family"))


def test_engine_reports_shared_account_as_a_clear_state(world):
    async def dav_for(user):
        raise gsync.SharedNextcloud()
    eng = gsync.Engine(world.st, dav_for, lambda a: RT, lambda *a: None, now=lambda: NOW[0])
    world.g.cals["c"] = FakeCal()
    row = world.st.add("bob", "g0000000000e2", "c")
    assert run(eng.run_one(dict(row))) == "nextcloud.shared_account"


def test_failed_reauth_push_is_retried(world, monkeypatch):
    from brain_api import google_worker as gw
    sent, fail = [], [True]

    async def notify(user, title, body):
        if fail[0]:
            raise RuntimeError("brain-assist down")
        sent.append(user)
    eng = gsync.Engine(world.st, lambda u: None, lambda a: RT, notify, now=lambda: NOW[0])
    world.st.add("bob", "g0000000000e3", "c")
    world.st.accounts["g0000000000e3"].update(needs_reauth=True)
    world.st.unnotified_reauth = lambda: [(a["user_id"], a["id"]) for a in world.st.accounts.values()
                                          if a["needs_reauth"] and not a["reauth_notified"]]
    assert run(gw.retry_notifications(eng)) == 1 and sent == []          # failed once, state kept
    fail[0] = False
    assert run(gw.retry_notifications(eng)) == 1 and sent == ["bob"]
    assert run(gw.retry_notifications(eng)) == 0                         # told: not again


def test_http_log_filter_hides_google_and_dav_urls():
    from brain_api import google_worker as gw
    f = gw._QuietGoogleUrls()
    rec = lambda m: logging.LogRecord("httpx", logging.INFO, "", 0, m, (), None)   # noqa: E731
    assert not f.filter(rec('HTTP Request: GET https://www.googleapis.com/calendar/v3/calendars/x%40y/events'))
    assert not f.filter(rec('HTTP Request: PUT https://nc.example.test/remote.php/dav/calendars/bob/x/a.ics'))
    assert f.filter(rec('HTTP Request: GET https://other.example.test/'))
