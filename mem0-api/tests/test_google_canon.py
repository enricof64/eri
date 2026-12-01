# SPDX-License-Identifier: AGPL-3.0-only
"""The canonical form: what counts as a change, and what must never count as one."""
import re

import pytest

pytest.importorskip("icalendar")

from mem0api import google_canon as C  # noqa: E402
from mem0api import google_ics as gics  # noqa: E402
from twoway_fakes import normalise  # noqa: E402


def gev(eid="a", **kw):
    d = {"id": eid, "iCalUID": eid + "@google.com", "status": "confirmed", "summary": "Meet",
         "updated": "2026-11-01T10:00:00.000Z",
         "start": {"dateTime": "2026-11-20T10:00:00+01:00", "timeZone": "Europe/Rome"},
         "end": {"dateTime": "2026-11-20T11:00:00+01:00", "timeZone": "Europe/Rome"}}
    d.update(kw)
    return d


def both(events):
    g = C.google_series(events)[0]
    ics = gics.build_series(events, marked=True)
    return g, C.nc_series(ics)[1], C.nc_series(normalise(ics))[1]


def test_google_and_nextcloud_agree_on_the_same_event_even_after_normalisation():
    for ev in (gev(), gev(description="<b>Hi</b><br>there", location="Room", transparency="transparent",
                          visibility="private", reminders={"useDefault": False, "overrides": [{"method": "popup", "minutes": 30}]}),
               gev(start={"date": "2026-12-24"}, end={"date": "2026-12-25"}),
               gev(summary="", attendees=[{"email": "x@example.org"}], organizer={"email": "o@example.org"})):
        g, n, n2 = both([ev])
        assert g == n == n2 and C.digest(g) == C.digest(n2)


def test_our_footer_is_not_part_of_the_description():
    ev = gev(description="mine", attendees=[{"email": "x@example.org", "displayName": "X"}], hangoutLink="https://meet.example/x")
    ics = gics.build_series([ev], marked=True)
    assert gics.FOOTER_MARK in ics and "X-ERI-GOOGLE-ID:a" in ics
    assert C.nc_series(ics)[1]["description"] == "mine"
    assert gics.FOOTER_MARK not in gics.build_series([ev])                      # the one-way mirror is unchanged


def test_real_changes_are_seen_one_field_at_a_time():
    g = C.google_series([gev()])[0]
    for key, other in (("summary", gev(summary="Other")), ("location", gev(location="X")),
                       ("start", gev(start={"dateTime": "2026-11-20T11:00:00+01:00", "timeZone": "Europe/Rome"})),
                       ("status", gev(status="tentative")), ("transp", gev(transparency="transparent")),
                       ("reminders", gev(reminders={"useDefault": False, "overrides": [{"minutes": 5}]}))):
        assert C.changed_keys(g, C.google_series([other])[0]) == {key}


def test_a_different_offset_for_the_same_instant_is_not_a_change():
    a = C.google_series([gev(start={"dateTime": "2026-11-20T10:00:00+01:00"}, end={"dateTime": "2026-11-20T11:00:00+01:00"})])[0]
    b = C.google_series([gev(start={"dateTime": "2026-11-20T09:00:00Z"}, end={"dateTime": "2026-11-20T10:00:00Z"})])[0]
    assert a == b


def test_merge3_disjoint_and_overlapping():
    base = C.google_series([gev()])[0]
    g = dict(base, location="Room")
    n = dict(base, summary="New")
    assert C.merge3(base, g, n) == dict(base, location="Room", summary="New")
    assert C.merge3(base, dict(base, summary="A"), dict(base, summary="B")) is None
    assert C.merge3(base, dict(base, summary="A"), dict(base, summary="A")) == dict(base, summary="A")


def test_rights_from_what_google_reports():
    mine = gev(organizer={"email": "me@example.org", "self": True})
    theirs = gev(organizer={"email": "boss@example.org"}, creator={"email": "boss@example.org"})
    assert C.google_rights([mine], "owner") == (True, True)
    assert C.google_rights([mine], "reader") == (False, False)
    assert C.google_rights([theirs], "owner") == (False, False)
    assert C.google_rights([dict(theirs, guestsCanModify=True)], "writer") == (True, False)    # edit, never delete
    assert C.google_rights([dict(mine, eventType="birthday")], "owner") == (False, False)
    assert C.google_rights([dict(mine, locked=True)], "owner") == (False, False)


def test_generated_google_ids_are_valid_and_stable():
    i = C.new_google_id("some-uid@example")
    assert re.fullmatch(r"[a-v0-9]{5,1024}", i) and i == C.new_google_id("some-uid@example")
    assert i != C.new_google_id("other")


def test_to_google_builds_patches_for_only_the_changed_keys():
    c = C.google_series([gev(recurrence=["RRULE:FREQ=WEEKLY"])])[0]
    assert set(C.to_google(c, {"summary"}, "Europe/Rome")) == {"summary"}
    full = C.to_google(c, None, "Europe/Rome")
    assert full["recurrence"] == ["RRULE:FREQ=WEEKLY"] and full["start"]["timeZone"] == "Europe/Rome"
    assert C.to_google(dict(c, reminders=[]), {"reminders"}, "")["reminders"] == {"useDefault": True}
