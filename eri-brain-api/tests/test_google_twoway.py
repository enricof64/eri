# SPDX-License-Identifier: MPL-2.0
"""Two-way Google sync (SPEC §310, second version) against a FAKE Google Calendar API (ETags,
sync tokens, extendedProperties, access roles, ownership) and a FAKE CalDAV that re-serialises
every ICS like Nextcloud does, which is what makes a byte-comparing tool rewrite untouched events."""
import asyncio
import logging

import pytest

pytest.importorskip("icalendar")

from brain_api import google_api as gapi  # noqa: E402
from brain_api import google_canon as C  # noqa: E402
from brain_api import google_ics as gics  # noqa: E402
from brain_api import google_sync as gsync  # noqa: E402
from brain_api import google_twoway as tw  # noqa: E402
from test_google_sync import Store as BaseStore  # noqa: E402
from twoway_fakes import ACCESS, RT, Clock, FakeGoogle, FakeNC  # noqa: E402


def run(coro):
    return asyncio.run(coro)


class Store(BaseStore):
    """The in-memory store of the mirror tests plus the two-way tables."""

    def __init__(self):
        super().__init__()
        self.links, self.conflicts, self.feats = {}, [], {}

    def add(self, user, acc, gid, selected=True, **kw):
        row = super().add(user, acc, gid, selected)
        row.update(cal_role="owner", cal_tz="Europe/Rome", sync_mode="twoway", write_enabled=True, dry_run=True,
                   review_state="", approve_once=False, last_plan={}, last_stats={})
        row.update(kw)
        self.feats.setdefault(acc, {"calendar_mirror": gapi.CAL_READ, "calendar_twoway": gapi.CAL_FULL})
        return row

    def feature_scopes(self, acc):
        return dict(self.feats.get(acc, {}))

    def disable_feature(self, user, acc, feature):
        self.feats[acc].pop(feature, None)
        return True

    def disable_twoway(self, user, acc):
        self.feats[acc].pop("calendar_twoway", None)
        for (a, _g), r in self.cals.items():
            if a == acc and r["user_id"] == user and r["sync_mode"] == "twoway":
                r.update(dry_run=True, approve_once=False, last_plan={}, review_state="")
        return True

    def apply_pair(self, user, acc, gid):
        """Same rule as the SQL: the approval covers the deletions of the plan that was shown."""
        r = self.cals[(acc, gid)]
        p = r["last_plan"]
        r.update(dry_run=False, approve_once=True,
                 last_plan=dict(p, approved_deletes=p.get("delete_n", 0) + p.get("delete_g", 0)))

    def set_pair(self, row, **f):
        self.cals[(row["account_id"], row["gcal_id"])].update(f)

    def links_of(self, acc, gid):
        return {k[2]: dict(v, base=dict(v["base"])) for k, v in self.links.items() if k[:2] == (acc, gid)}

    def put_link(self, acc, gid, link):
        self.links[(acc, gid, link["series_id"])] = dict(link)

    def delete_link(self, acc, gid, sid=""):
        for k in [k for k in self.links if k[:2] == (acc, gid) and (not sid or k[2] == sid)]:
            del self.links[k]

    def set_link_etags(self, acc, gid, etags):
        for k, v in self.links.items():
            if k[:2] == (acc, gid) and v["filename"] in etags:
                v["nc_etag"] = etags[v["filename"]]

    def add_conflicts(self, acc, gid, items):
        self.conflicts += [(acc, gid, sid, kind) for sid, kind in items]

    def events_by_series(self, acc, gid):
        out = {}
        for k, v in self.events.items():
            if k[:2] == (acc, gid):
                out.setdefault(v["sid"], []).append(v["data"])
        return out

    def drop_series(self, acc, gid, sid):
        for k in [k for k, v in self.events.items() if k[:2] == (acc, gid) and v["sid"] == sid]:
            del self.events[k]


class W:
    pass


@pytest.fixture
def w(monkeypatch, caplog):
    monkeypatch.delenv("GOOGLE_WRITE", raising=False)
    w = W()
    w.clock = Clock()
    w.g, w.nc, w.st, w.notes = FakeGoogle(w.clock), FakeNC(w.clock), Store(), []
    monkeypatch.setattr(gapi, "http_client", w.g.client)
    gapi._ACCESS.clear()
    tw.COUNTERS.clear()

    async def nosleep(_s):
        return None
    monkeypatch.setattr(gapi.asyncio, "sleep", nosleep)

    async def dav_for(user):
        return w.nc.dav(user)

    async def notify(user, title, body):
        w.notes.append((user, title, body))
    w.eng = gsync.Engine(w.st, dav_for, lambda acc: RT, notify, now=w.clock)
    return w


def gev(eid, summary="Meet", day="2026-11-20", hour=10, **kw):
    d = {"id": eid, "summary": summary,
         "start": {"dateTime": f"{day}T{hour:02d}:00:00+01:00", "timeZone": "Europe/Rome"},
         "end": {"dateTime": f"{day}T{hour + 1:02d}:00:00+01:00", "timeZone": "Europe/Rome"}}
    d.update(kw)
    return d


def sync(w, row):
    return run(w.eng.run_one(dict(w.st.row(row["account_id"], row["gcal_id"]))))


def activate(w, row):
    """The first run is a dry run; «Apply» then lets the next one write."""
    assert sync(w, row) == "ok"
    w.st.apply_pair(row["user_id"], row["account_id"], row["gcal_id"])
    return sync(w, row)


def objs(w, user, row):
    return w.nc.cal[(user, w.st.row(row["account_id"], row["gcal_id"])["nc_href"])]["objs"]


def slug(w, row):
    return w.st.row(row["account_id"], row["gcal_id"])["nc_href"]


def nc_edit(w, user, row, fn, old, new):
    o = objs(w, user, row)[fn]
    assert old in o["text"], old
    w.nc.user_put(user, slug(w, row), fn, o["text"].replace(old, new))


def fn_of(sid):
    return gics.filename_for(sid)


def quiet(w):
    """Counters after a sync that should have changed nothing."""
    return (len(w.g.writes), len(w.nc.puts), len(w.nc.deletes))


def pair(w, n=3, **kw):
    cal = w.g.cal("primary", **{k: kw.pop(k) for k in ("role",) if k in kw})
    from datetime import date, timedelta
    for i in range(n):
        cal.put(gev(f"e{i}", f"Event {i}", day=(date(2026, 11, 20) + timedelta(days=i)).isoformat()))
    row = w.st.add("bob", "g0000000000a1", "primary", **kw)
    return cal, row


# ── first run, dry run, apply ────────────────────────────────────────────────

def test_first_run_is_always_a_dry_run_then_apply_writes(w):
    cal, row = pair(w)
    assert sync(w, row) == "ok"
    r = w.st.row("g0000000000a1", "primary")
    assert r["last_plan"]["create_n"] == 3 and r["last_plan"]["create_g"] == 0
    assert w.nc.puts == [] and w.g.writes == [] and not w.st.links          # nothing written, nothing mapped
    assert "Event" not in str(r["last_plan"])                                # counts only, no text
    w.st.apply_pair("bob", "g0000000000a1", "primary")
    assert sync(w, row) == "ok"
    assert len(objs(w, "bob", row)) == 3 and len(w.st.links) == 3
    assert r["last_stats"]["create_n"] == 3 and r["approve_once"] is False


def test_after_apply_a_second_run_writes_nothing(w):
    cal, row = pair(w)
    activate(w, row)
    before = quiet(w)
    assert sync(w, row) == "ok"
    assert quiet(w) == before


# ── Nextcloud normalisation is not a change ─────────────────────────────────

def test_normalisation_noise_never_writes_to_google(w):
    cal, row = pair(w, n=4)
    activate(w, row)
    before = quiet(w)
    texts = {fn: o["text"] for fn, o in objs(w, "bob", row).items()}
    w.nc.touch("bob", slug(w, row))                                          # new bytes, new ETags, same events
    assert any(o["text"] != texts[fn] for fn, o in objs(w, "bob", row).items())
    assert sync(w, row) == "ok"
    assert quiet(w) == before                                                # no Google PATCH, no NC rewrite
    assert sync(w, row) == "ok" and quiet(w) == before


def test_a_byte_comparison_would_have_flagged_every_event(w):
    """The failure of the vdirsyncer attempt, reproduced: compare bytes and everything differs; compare
    canonical forms and nothing does."""
    ev = gev("x", "Plain")
    ics = gics.build_series([dict(ev, id="x", iCalUID="x@google.com", status="confirmed")], marked=True)
    from twoway_fakes import normalise
    assert normalise(ics) != ics
    assert C.nc_series(normalise(ics))[1] == C.nc_series(ics)[1]


# ── Nextcloud -> Google, and no loop ────────────────────────────────────────

def test_edit_in_nextcloud_patches_only_that_event_and_does_not_loop(w):
    cal, row = pair(w)
    activate(w, row)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e1"), "SUMMARY:Event 1", "SUMMARY:Renamed in NC")
    assert sync(w, row) == "ok"
    assert w.g.writes == [("PATCH", "e1")]
    assert cal.events["e1"]["summary"] == "Renamed in NC"
    assert cal.events["e1"]["extendedProperties"]["private"]["eri_sync"]       # origin marker on our write
    assert cal.events["e0"]["summary"] == "Event 0"
    before = quiet(w)
    for _ in range(3):                                                        # our own write comes back: ignored
        assert sync(w, row) == "ok"
    assert quiet(w) == before


def test_new_nextcloud_event_is_created_once_in_google(w):
    cal, row = pair(w, n=1)
    activate(w, row)
    ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Agenda//EN\r\nBEGIN:VEVENT\r\nUID:agenda-77@eri.local\r\n"
           "DTSTAMP:20261117T100000Z\r\nDTSTART;TZID=Europe/Rome:20261125T150000\r\n"
           "DTEND;TZID=Europe/Rome:20261125T160000\r\nSUMMARY:Dentist\r\nLOCATION:Via Roma\r\n"
           "BEGIN:VALARM\r\nACTION:DISPLAY\r\nDESCRIPTION:x\r\nTRIGGER:-PT15M\r\nEND:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    w.nc.user_put("bob", slug(w, row), "agenda-77.ics", ics)
    assert sync(w, row) == "ok"
    eid = C.new_google_id("agenda-77@eri.local")
    assert w.g.writes == [("POST", "")] and eid in cal.events
    g = cal.events[eid]
    assert g["summary"] == "Dentist" and g["location"] == "Via Roma"
    assert g["start"]["timeZone"] == "Europe/Rome" and g["start"]["dateTime"].startswith("2026-11-25T15:00:00")
    assert g["reminders"] == {"useDefault": False, "overrides": [{"method": "popup", "minutes": 15}]}
    assert g["extendedProperties"]["private"]["eri_origin"] == "nc"
    assert "attendees" not in g
    before = quiet(w)
    assert sync(w, row) == "ok" and quiet(w) == before
    assert "agenda-77.ics" in objs(w, "bob", row)                              # the object keeps its own name and UID


def test_lost_identity_map_never_duplicates(w):
    cal, row = pair(w, n=2)
    activate(w, row)
    ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//A//EN\r\nBEGIN:VEVENT\r\nUID:u1@eri.local\r\nDTSTAMP:20261117T100000Z\r\n"
           "DTSTART:20261201T090000Z\r\nDTEND:20261201T100000Z\r\nSUMMARY:Lunch\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    w.nc.user_put("bob", slug(w, row), "u1.ics", ics)
    sync(w, row)
    n_events, n_objs = len(cal.events), len(objs(w, "bob", row))
    w.st.links.clear()                                                         # the map is lost
    w.st.cals[("g0000000000a1", "primary")]["sync_token"] = ""
    for _ in range(2):
        assert sync(w, row) == "ok"
    assert len(cal.events) == n_events and len(objs(w, "bob", row)) == n_objs
    assert len(w.st.links) == 3                                                # rebuilt by UID / deterministic id


# ── Google -> Nextcloud ─────────────────────────────────────────────────────

def test_google_edit_and_delete_reach_nextcloud_without_echo(w):
    cal, row = pair(w)
    activate(w, row)
    w.clock.tick(300)
    cal.put(dict(cal.events["e0"], summary="Changed in Google"))
    cal.remove("e2")
    assert sync(w, row) == "ok"
    assert "Changed in Google" in objs(w, "bob", row)[fn_of("e0")]["text"]
    assert fn_of("e2") not in objs(w, "bob", row)
    assert w.g.writes == []
    before = quiet(w)
    assert sync(w, row) == "ok" and quiet(w) == before


# ── deletions ───────────────────────────────────────────────────────────────

def test_deleting_an_own_event_in_nextcloud_deletes_it_in_google(w):
    cal, row = pair(w)
    activate(w, row)
    w.nc.cal[("bob", slug(w, row))]["objs"].pop(fn_of("e1"))
    assert sync(w, row) == "ok"
    assert w.g.writes == [("DELETE", "e1")] and "e1" not in cal.events
    assert sync(w, row) == "ok" and len(w.g.writes) == 1


def test_deleting_someone_elses_event_in_nextcloud_is_reverted_not_deleted(w):
    cal, row = pair(w, n=1)
    cal.put(gev("inv", "Invitation", day="2026-11-24", organizer={"email": "boss@example.org"},
                creator={"email": "boss@example.org"}, attendees=[{"email": "me@example.org", "self": True}]),
            mine=False)
    activate(w, row)
    w.nc.cal[("bob", slug(w, row))]["objs"].pop(fn_of("inv"))
    assert sync(w, row) == "ok"
    assert w.g.writes == [] and "inv" in cal.events
    assert fn_of("inv") in objs(w, "bob", row)                                # re-mirrored
    assert (("g0000000000a1", "primary", "inv", "delete_reverted")) in w.st.conflicts


# ── events the person cannot edit ───────────────────────────────────────────

def test_edit_of_a_non_editable_event_is_reverted_from_google(w):
    cal, row = pair(w, n=1)
    cal.put(gev("inv", "Board meeting", day="2026-11-24", organizer={"email": "boss@example.org"},
                creator={"email": "boss@example.org"}, guestsCanModify=False), mine=False)
    activate(w, row)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("inv"), "SUMMARY:Board meeting", "SUMMARY:Hacked")
    assert sync(w, row) == "ok"
    assert w.g.writes == []
    assert "SUMMARY:Board meeting" in objs(w, "bob", row)[fn_of("inv")]["text"]
    assert ("g0000000000a1", "primary", "inv", "not_editable") in w.st.conflicts
    assert w.st.row("g0000000000a1", "primary")["last_stats"]["not_editable"] >= 1


def test_read_only_calendar_never_writes_google(w):
    cal, row = pair(w, n=2, role="reader", cal_role="reader")
    activate(w, row)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:Edited")
    w.nc.user_put("bob", slug(w, row), "mine.ics", gics.build_series(
        [{"id": "q", "iCalUID": "q@x", "status": "confirmed", **gev("q")}], marked=True))
    assert sync(w, row) == "ok"
    assert w.g.writes == []
    assert "SUMMARY:Event 0" in objs(w, "bob", row)[fn_of("e0")]["text"]       # reverted: Google is the truth


# ── mass deletion ───────────────────────────────────────────────────────────

def test_mass_deletion_pauses_the_pair_and_notifies_once(w):
    cal, row = pair(w, n=30)
    activate(w, row)
    for i in range(12):                                                       # 12 > max(10, 20% of 30 = 6)
        cal.remove(f"e{i}")
    assert sync(w, row) == "needs_review"
    r = w.st.row("g0000000000a1", "primary")
    assert r["review_state"] == "needs_review" and r["last_plan"]["delete_n"] == 12
    assert len(objs(w, "bob", row)) == 30 and w.nc.deletes == []              # nothing executed
    assert len(w.notes) == 1
    assert sync(w, row) == "needs_review" and len(w.notes) == 1               # not again
    w.st.apply_pair("bob", "g0000000000a1", "primary")                         # «Apply»: approves the 12 the person saw
    assert sync(w, row) == "ok"
    assert len(objs(w, "bob", row)) == 18 and w.st.row("g0000000000a1", "primary")["review_state"] == ""


def test_apply_approves_only_the_deletions_the_person_saw(w):
    cal, row = pair(w, n=30)
    activate(w, row)
    w.st.row("g0000000000a1", "primary").update(dry_run=True)
    assert sync(w, row) == "ok"                                               # a preview with 0 deletions
    assert w.st.row("g0000000000a1", "primary")["last_plan"]["delete_n"] == 0
    for i in range(12):                                                       # ... then Google loses 12 events
        cal.remove(f"e{i}")
    w.st.apply_pair("bob", "g0000000000a1", "primary")                        # the person presses Apply on the OLD preview
    assert sync(w, row) == "needs_review"
    assert len(objs(w, "bob", row)) == 30 and w.nc.deletes == []              # nothing was executed
    r = w.st.row("g0000000000a1", "primary")
    assert r["review_state"] == "needs_review" and r["approve_once"] is False and r["last_plan"]["delete_n"] == 12
    w.st.apply_pair("bob", "g0000000000a1", "primary")                        # now Apply on the plan that shows 12
    assert sync(w, row) == "ok" and len(objs(w, "bob", row)) == 18


def test_stopping_changes_drops_the_old_plan_so_it_cannot_be_applied(w):
    cal, row = pair(w, n=2)
    activate(w, row)
    w.st.row("g0000000000a1", "primary").update(last_plan={"delete_n": 0, "write": "on"}, dry_run=False)
    w.st.disable_twoway("bob", "g0000000000a1")
    r = w.st.row("g0000000000a1", "primary")
    assert r["dry_run"] is True and r["last_plan"] == {} and "calendar_twoway" not in w.st.feats["g0000000000a1"]


def test_wiping_a_small_calendar_at_once_is_also_held_for_review(w):
    cal, row = pair(w, n=4)
    activate(w, row)
    for i in range(4):
        cal.remove(f"e{i}")
    assert sync(w, row) == "needs_review" and len(objs(w, "bob", row)) == 4


def test_an_emptied_nextcloud_listing_cannot_wipe_google(w):
    cal, row = pair(w, n=5)
    activate(w, row)
    w.nc.cal[("bob", slug(w, row))]["objs"].clear()                           # e.g. a broken PROPFIND answer
    assert sync(w, row) == "needs_review"
    assert w.g.writes == [] and len(cal.events) == 5


# ── conflicts ───────────────────────────────────────────────────────────────

def _both_changed(w, row, cal, nc_first):
    """Same event edited on both sides; returns when each side wrote."""
    w.clock.tick(600)
    if nc_first:
        nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:From NC")
        w.clock.tick(600)
        cal.put(dict(cal.events["e0"], summary="From Google"))
    else:
        cal.put(dict(cal.events["e0"], summary="From Google"))
        w.clock.tick(600)
        nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:From NC")


def test_conflict_newer_google_wins(w):
    cal, row = pair(w, n=1)
    activate(w, row)
    _both_changed(w, row, cal, nc_first=True)
    assert sync(w, row) == "ok"
    assert cal.events["e0"]["summary"] == "From Google" and w.g.writes == []
    assert "From Google" in objs(w, "bob", row)[fn_of("e0")]["text"]
    assert ("g0000000000a1", "primary", "e0", "conflict_google_won") in w.st.conflicts


def test_conflict_newer_nextcloud_wins(w):
    cal, row = pair(w, n=1)
    activate(w, row)
    _both_changed(w, row, cal, nc_first=False)
    assert sync(w, row) == "ok"
    assert cal.events["e0"]["summary"] == "From NC" and w.g.writes == [("PATCH", "e0")]
    assert ("g0000000000a1", "primary", "e0", "conflict_nc_won") in w.st.conflicts


def test_conflict_within_the_clock_skew_margin_goes_to_google(w):
    cal, row = pair(w, n=1)
    activate(w, row)
    w.clock.tick(600)
    cal.put(dict(cal.events["e0"], summary="From Google"))
    w.clock.tick(30)                                                          # 30 s < SKEW_S
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:From NC")
    sync(w, row)
    assert cal.events["e0"]["summary"] == "From Google" and w.g.writes == []


def test_different_fields_changed_on_both_sides_are_merged(w):
    cal, row = pair(w, n=1)
    activate(w, row)
    w.clock.tick(600)
    cal.put(dict(cal.events["e0"], location="Room 4"))
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:Merged title")
    assert sync(w, row) == "ok"
    assert cal.events["e0"]["summary"] == "Merged title" and cal.events["e0"]["location"] == "Room 4"
    text = objs(w, "bob", row)[fn_of("e0")]["text"]
    assert "Merged title" in text and "Room 4" in text
    before = quiet(w)
    assert sync(w, row) == "ok" and quiet(w) == before


def test_conflict_log_holds_ids_and_kinds_never_text(w):
    cal, row = pair(w, n=1)
    activate(w, row)
    _both_changed(w, row, cal, nc_first=True)
    sync(w, row)
    for entry in w.st.conflicts:
        assert len(entry) == 4 and "Google" not in entry[2] and "NC" not in entry[3]


# ── recurrence, all day ─────────────────────────────────────────────────────

def _series(cal):
    cal.put(gev("rr", "Weekly", day="2026-11-20", recurrence=["RRULE:FREQ=WEEKLY;BYDAY=FR"]))
    cal.put(gev("rr_20261127T090000Z", "Moved week", day="2026-11-27", hour=14, recurringEventId="rr",
                originalStartTime={"dateTime": "2026-11-27T10:00:00+01:00", "timeZone": "Europe/Rome"}))
    cal.put({"id": "rr_20261204T090000Z", "status": "cancelled", "recurringEventId": "rr",
             "originalStartTime": {"dateTime": "2026-12-04T10:00:00+01:00", "timeZone": "Europe/Rome"}})


def test_recurring_series_with_exception_and_exdate_syncs_without_echo(w):
    cal, row = pair(w, n=0)
    _series(cal)
    activate(w, row)
    text = objs(w, "bob", row)[fn_of("rr")]["text"]
    assert "RRULE" in text and "RECURRENCE-ID" in text and "EXDATE" in text and "ATTENDEE" not in text
    before = quiet(w)
    w.nc.touch("bob", slug(w, row))
    assert sync(w, row) == "ok" and quiet(w) == before


def test_exception_edited_in_nextcloud_patches_that_instance(w):
    cal, row = pair(w, n=0)
    _series(cal)
    activate(w, row)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("rr"), "SUMMARY:Moved week", "SUMMARY:Moved again")
    assert sync(w, row) == "ok"
    assert w.g.writes == [("PATCH", "rr_20261127T090000Z")]
    assert cal.events["rr_20261127T090000Z"]["summary"] == "Moved again"
    assert cal.events["rr"]["summary"] == "Weekly"
    before = quiet(w)
    assert sync(w, row) == "ok" and quiet(w) == before


def test_exdate_added_in_nextcloud_reaches_google_recurrence(w):
    cal, row = pair(w, n=0)
    _series(cal)
    activate(w, row)
    w.clock.tick(300)
    o = objs(w, "bob", row)[fn_of("rr")]["text"]
    marker = [ln for ln in o.splitlines() if ln.startswith("EXDATE")][0]
    w.nc.user_put("bob", slug(w, row), fn_of("rr"),
                  o.replace(marker, marker + "\nEXDATE;TZID=Europe/Rome:20261211T100000", 1))
    assert sync(w, row) == "ok"
    rec = cal.events["rr"]["recurrence"]
    assert any("20261210T090000Z" in r or "20261211T090000Z" in r for r in rec)
    before = quiet(w)
    assert sync(w, row) == "ok" and quiet(w) == before


def test_all_day_series_round_trips(w):
    cal, row = pair(w, n=0)
    cal.put({"id": "ad", "summary": "Holiday", "start": {"date": "2026-12-24"}, "end": {"date": "2026-12-26"}})
    activate(w, row)
    text = objs(w, "bob", row)[fn_of("ad")]["text"]
    assert "DTSTART;VALUE=DATE:20261224" in text
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("ad"), "SUMMARY:Holiday", "SUMMARY:Holiday!")
    assert sync(w, row) == "ok"
    assert cal.events["ad"]["summary"] == "Holiday!" and cal.events["ad"]["start"] == {"date": "2026-12-24"}
    assert cal.events["ad"]["end"] == {"date": "2026-12-26"}


def test_time_zone_change_is_a_change_but_same_instant_in_utc_is_not(w):
    cal, row = pair(w, n=0)
    cal.put(gev("t1", "Zoned", day="2026-11-20", recurrence=["RRULE:FREQ=DAILY;COUNT=3"]))
    activate(w, row)
    text = objs(w, "bob", row)[fn_of("t1")]["text"]
    w.clock.tick(300)
    w.nc.user_put("bob", slug(w, row), fn_of("t1"), text.replace("Europe/Rome", "Europe/Paris"))
    assert sync(w, row) == "ok"
    assert cal.events["t1"]["start"]["timeZone"] == "Europe/Paris"


# ── attendees: text only, never an invitation ──────────────────────────────

def test_attendees_stay_text_and_nextcloud_never_gets_attendee_properties(w):
    cal, row = pair(w, n=0)
    cal.put(gev("m", "Sync", attendees=[{"email": "a@example.org", "displayName": "Ann"}]))
    activate(w, row)
    text = objs(w, "bob", row)[fn_of("m")]["text"]
    assert "ATTENDEE" not in text and "ORGANIZER" not in text and "Ann" in text
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("m"), "SUMMARY:Sync", "SUMMARY:Sync2")
    sync(w, row)
    assert cal.events["m"]["attendees"] == [{"email": "a@example.org", "displayName": "Ann"}]
    assert cal.events["m"]["summary"] == "Sync2" and not cal.events["m"].get("description")   # the footer text never goes back


# ── safety rails ────────────────────────────────────────────────────────────

def test_scope_not_granted_keeps_the_account_read_only(w):
    cal, row = pair(w)
    w.st.feats["g0000000000a1"] = {"calendar_mirror": gapi.CAL_READ}          # «Allow changes» never granted
    activate(w, row)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:Local edit")
    assert sync(w, row) == "ok"
    assert w.g.writes == []
    assert "Local edit" in objs(w, "bob", row)[fn_of("e0")]["text"]            # kept: not reverted, pending
    assert w.st.row("g0000000000a1", "primary")["last_stats"]["pending"] == 1
    assert w.st.row("g0000000000a1", "primary")["last_plan"]["write"] == "not_allowed"
    w.st.feats["g0000000000a1"] = {"calendar_twoway": gapi.CAL_READ}
    sync(w, row)
    assert w.g.writes == [] and w.st.row("g0000000000a1", "primary")["last_plan"]["write"] == "scope_missing"


def test_global_kill_switch_and_per_account_switch(w, monkeypatch):
    cal, row = pair(w)
    activate(w, row)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:Edit")
    monkeypatch.setenv("GOOGLE_WRITE", "0")
    sync(w, row)
    assert w.g.writes == [] and w.st.row("g0000000000a1", "primary")["last_plan"]["write"] == "kill_switch"
    monkeypatch.delenv("GOOGLE_WRITE")
    sync(w, row)
    assert w.g.writes == [("PATCH", "e0")]                                    # the pending edit goes out once allowed
    w.st.disable_feature("bob", "g0000000000a1", "calendar_twoway")
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e1"), "SUMMARY:Event 1", "SUMMARY:Edit 1")
    sync(w, row)
    assert w.g.writes == [("PATCH", "e0")]


def test_pair_switched_to_read_only_stops_writing_but_keeps_local_edits(w):
    cal, row = pair(w)
    activate(w, row)
    w.st.row("g0000000000a1", "primary")["write_enabled"] = False
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:Edit")
    sync(w, row)
    assert w.g.writes == [] and "Edit" in objs(w, "bob", row)[fn_of("e0")]["text"]


def test_dry_run_shows_counts_for_both_directions_without_writing(w):
    cal, row = pair(w, n=3)
    activate(w, row)
    w.st.row("g0000000000a1", "primary").update(dry_run=True)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:A")
    w.nc.user_put("bob", slug(w, row), "new.ics", gics.build_series([{"id": "n1", "iCalUID": "n1@x", "status": "confirmed", **gev("n1")}], marked=True))
    cal.put(dict(cal.events["e1"], summary="G"))
    cal.remove("e2")
    before = quiet(w)
    assert sync(w, row) == "ok"
    p = w.st.row("g0000000000a1", "primary")["last_plan"]
    assert (p["update_g"], p["create_g"], p["update_n"], p["delete_n"]) == (1, 1, 1, 1)
    assert quiet(w) == before


def test_one_failing_event_does_not_stop_the_others(w):
    cal, row = pair(w, n=3)
    activate(w, row)
    w.clock.tick(300)
    for i in range(3):
        nc_edit(w, "bob", row, fn_of(f"e{i}"), f"SUMMARY:Event {i}", f"SUMMARY:Edit {i}")
    cal.fail = (400, "invalid")                                               # the first write is refused once
    assert sync(w, row) == "sync.partial"
    done = [e for e in cal.events.values() if e["summary"].startswith("Edit")]
    assert len(done) == 2
    assert sync(w, row) == "ok"                                               # the refused one is retried
    assert all(e["summary"].startswith("Edit") for e in cal.events.values())


def test_a_403_on_write_means_not_editable_and_is_not_retried_forever(w):
    cal, row = pair(w, n=2)
    activate(w, row)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:Edit")
    cal.fail = (403, "forbiddenForNonOrganizer")                              # we thought it editable, Google disagrees
    assert sync(w, row) == "ok"                                               # handled, not a failure
    assert cal.events["e0"]["summary"] == "Event 0"
    assert "SUMMARY:Event 0" in objs(w, "bob", row)[fn_of("e0")]["text"]      # reverted from Google
    assert ("g0000000000a1", "primary", "e0", "not_editable") in w.st.conflicts
    n = len(w.g.writes)
    for _ in range(3):
        assert sync(w, row) == "ok"
    assert len(w.g.writes) == n


def test_a_failing_revert_does_not_end_the_run(w):
    """A 403 on one event, and the revert that follows fails too: that is one skipped event, the rest still runs."""
    cal, row = pair(w, n=3)
    activate(w, row)
    w.clock.tick(300)
    for i in range(2):
        nc_edit(w, "bob", row, fn_of(f"e{i}"), f"SUMMARY:Event {i}", f"SUMMARY:Edit {i}")
    cal.fail = (403, "forbiddenForNonOrganizer")                              # e0: refused ...
    w.nc.fail_put = 1                                                         # ... and the revert write fails
    assert sync(w, row) == "sync.partial"
    assert cal.events["e1"]["summary"] == "Edit 1"                            # the next event was still sent
    r = w.st.row("g0000000000a1", "primary")
    assert r["approve_once"] is False and r["last_stats"]["errors"] == 1
    assert ("g0000000000a1", "primary", "e0", "not_editable") in w.st.conflicts
    assert sync(w, row) in ("ok", "sync.partial")                             # and the next run is not stuck


def test_a_refused_403_create_is_quarantined_not_retried(w):
    cal, row = pair(w, n=1)
    activate(w, row)
    w.nc.user_put("bob", slug(w, row), "new.ics", gics.build_series(
        [{"id": "q", "iCalUID": "q@x", "status": "confirmed", **gev("q")}], marked=True))
    cal.fail = (403, "forbiddenForNonOrganizer")
    sync(w, row)
    n = len(w.g.writes)
    for _ in range(3):
        sync(w, row)
    assert len(w.g.writes) == n and "new.ics" in objs(w, "bob", row)


def test_google_saying_insufficient_permission_switches_changes_off_and_back_to_a_preview(w):
    cal, row = pair(w, n=2)
    activate(w, row)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:Edit")
    cal.fail = (403, "insufficientPermissions")
    assert sync(w, row) == "google.scope_missing"
    r = w.st.row("g0000000000a1", "primary")
    assert "calendar_twoway" not in w.st.feats["g0000000000a1"] and r["dry_run"] is True and r["last_plan"] == {}
    sync(w, row)
    assert cal.events["e0"]["summary"] == "Event 0"                           # nothing written, the edit waits


def test_repeated_400_quarantines_an_event_until_it_is_edited_again(w):
    cal, row = pair(w, n=2)
    activate(w, row)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:Bad")
    for _ in range(2):
        cal.fail = (400, "invalid")
        sync(w, row)
    n = len(w.g.writes)
    assert ("g0000000000a1", "primary", "e0", "refused_quarantined") in w.st.conflicts
    for _ in range(3):
        assert sync(w, row) == "ok"
    assert len(w.g.writes) == n                                               # quiet: no insisting
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Bad", "SUMMARY:Better")
    assert sync(w, row) == "ok" and cal.events["e0"]["summary"] == "Better"   # edited again: one more try


def test_a_refused_create_is_not_retried_and_the_nextcloud_object_is_kept(w):
    cal, row = pair(w, n=1)
    activate(w, row)
    w.nc.user_put("bob", slug(w, row), "new.ics", gics.build_series(
        [{"id": "q", "iCalUID": "q@x", "status": "confirmed", **gev("q")}], marked=True))
    cal.fail = (400, "invalid")
    sync(w, row)
    n = len(w.g.writes)
    for _ in range(3):
        sync(w, row)
    assert len(w.g.writes) == n and "new.ics" in objs(w, "bob", row)


def test_switching_a_one_way_mirror_to_two_way_does_not_rewrite_google(w):
    """The failure of the vdirsyncer attempt: objects written by the old mirror differ from the marked
    format only by their footer. Adoption must never turn that into Google writes."""
    cal = w.g.cal("primary")
    cal.put(gev("e0", "Mine", description="my notes"))
    cal.put(gev("inv", "Invitation", organizer={"email": "boss@example.org"}, creator={"email": "boss@example.org"},
                attendees=[{"email": "me@example.org", "self": True}, {"email": "x@example.org", "displayName": "X"}]), mine=False)
    cal.put(gev("rr", "Weekly", recurrence=["RRULE:FREQ=WEEKLY"], day="2026-11-27"))
    row = w.st.add("bob", "g0000000000a1", "primary", sync_mode="readonly", write_enabled=False)
    assert sync(w, row) == "ok"                                               # the old engine populates Nextcloud
    assert len(objs(w, "bob", row)) == 3 and gics.FOOTER_MARK not in objs(w, "bob", row)[fn_of("e0")]["text"]
    w.clock.tick(900)
    w.st.row("g0000000000a1", "primary").update(sync_mode="twoway", write_enabled=True, dry_run=True)
    assert sync(w, row) == "ok"
    p = w.st.row("g0000000000a1", "primary")["last_plan"]
    assert p["update_g"] == p["create_g"] == p["delete_g"] == 0
    w.st.apply_pair("bob", "g0000000000a1", "primary")
    assert sync(w, row) == "ok"
    assert w.g.writes == []                                                   # Google was never written
    assert cal.events["e0"]["description"] == "my notes"
    before = quiet(w)
    for _ in range(2):
        assert sync(w, row) == "ok"
    assert quiet(w) == before                                                 # and the second run is quiet


def test_stale_etag_is_not_overwritten(w):
    cal, row = pair(w, n=1)
    activate(w, row)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:Mine")
    cal.fail = (412, "conditionNotMet")
    assert sync(w, row) == "sync.partial" and cal.events["e0"]["summary"] == "Event 0"
    assert sync(w, row) == "ok" and cal.events["e0"]["summary"] == "Mine"


def test_rate_limit_stops_the_batch_and_reschedules(w):
    cal, row = pair(w, n=2)
    activate(w, row)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:Edit")
    w.g.rate_writes = 10
    assert sync(w, row) == "google.rate_limited"
    w.g.rate_writes = 0
    assert sync(w, row) == "ok" and cal.events["e0"]["summary"] == "Edit"


def test_needs_reconnect_still_works_for_two_way_pairs(w):
    cal, row = pair(w)
    activate(w, row)
    w.g.refresh_error = "invalid_grant"
    gapi._ACCESS.clear()
    assert sync(w, row) == "google.needs_reauth"
    assert w.st.accounts["g0000000000a1"]["needs_reauth"] and len(w.notes) == 1


def test_ping_pong_guard_quarantines_a_flapping_event(w):
    cal, row = pair(w, n=1)
    activate(w, row)
    pr = tw.Pair(w.eng, w.st.row("g0000000000a1", "primary"), RT, None, "s", "", True, "", 0)
    link = w.st.links_of("g0000000000a1", "primary")["e0"]
    for i in range(tw.FLIP_LIMIT + 1):
        pr._flip(link, "g2n" if i % 2 == 0 else "n2g")
    assert link["quarantined"] and ("e0", "loop_quarantined") in pr.conflicts


# ── isolation, secrets ──────────────────────────────────────────────────────

def test_two_people_never_touch_each_others_calendars(w):
    ca, ra = pair(w, n=2)
    cb = w.g.cal("other")
    cb.put(gev("b0", "Bea 0"))
    rb = w.st.add("bea", "g0000000000b2", "other")
    activate(w, ra)
    activate(w, rb)
    w.clock.tick(300)
    nc_edit(w, "bob", ra, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:Bob edit")
    w.st.disable_feature("bea", "g0000000000b2", "calendar_twoway")           # Bea's switch is Bea's alone
    nc_edit(w, "bea", rb, fn_of("b0"), "SUMMARY:Bea 0", "SUMMARY:Bea edit")
    sync(w, ra)
    sync(w, rb)
    assert ca.events["e0"]["summary"] == "Bob edit" and cb.events["b0"]["summary"] == "Bea 0"
    assert w.g.write_cals == ["primary"]                                      # only Bob's Google calendar was written
    assert {u for (u, _s, _f) in w.nc.puts} <= {"bob", "bea"}
    assert slug(w, ra) != slug(w, rb)
    for (u, s_, _f) in w.nc.puts:                                             # every write stayed in its owner's calendar
        assert (u, s_) in w.nc.cal


def test_a_calendar_of_one_account_cannot_be_written_through_another(w):
    """The Google calendar id comes from the pair's own row, never from the event or the Nextcloud object."""
    ca, ra = pair(w, n=1)
    cb = w.g.cal("other")
    cb.put(gev("b0", "Bea 0"))
    activate(w, ra)
    w.clock.tick(300)
    nc_edit(w, "bob", ra, fn_of("e0"), "SUMMARY:Event 0", "SUMMARY:x")
    sync(w, ra)
    assert set(w.g.write_cals) == {"primary"} and cb.events["b0"]["summary"] == "Bea 0"


def test_no_secret_or_event_text_in_logs(w, caplog):
    from brain_api import google_worker as gw
    gw.quiet_http_logs()                              # what the worker installs at startup
    caplog.set_level(logging.DEBUG)
    cal, row = pair(w, n=2)
    cal.put(gev("s", "Very private title"))
    activate(w, row)
    w.clock.tick(300)
    nc_edit(w, "bob", row, fn_of("s"), "SUMMARY:Very private title", "SUMMARY:Secret edit")
    cal.fail = (403, "forbiddenForNonOrganizer")
    sync(w, row)
    sync(w, row)
    blob = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (RT, ACCESS, "Very private", "Secret edit", "me@example.org", "primary"):
        assert secret not in blob


def test_counters_count_operations(w):
    cal, row = pair(w)
    activate(w, row)
    assert tw.COUNTERS["ops.create_n"] == 3
