# SPDX-License-Identifier: AGPL-3.0-only
"""Google event JSON -> one .ics per series: recurrence + exceptions in one resource, no
ORGANIZER/ATTENDEE, all-day, time zones, determinism."""
import pytest

pytest.importorskip("icalendar")

from icalendar import Calendar  # noqa: E402

from mem0api import google_ics as gi  # noqa: E402


def parse(text):
    return Calendar.from_ical(text)


def ev(**kw):
    base = {"id": "e1", "iCalUID": "e1@google.com", "status": "confirmed", "summary": "Lunch",
            "updated": "2026-11-01T10:00:00.000Z",
            "start": {"dateTime": "2026-11-20T12:00:00+01:00", "timeZone": "Europe/Rome"},
            "end": {"dateTime": "2026-11-20T13:00:00+01:00", "timeZone": "Europe/Rome"}}
    base.update(kw)
    return base


def test_single_timed_event_has_tzid_and_vtimezone():
    text = gi.build_series([ev()])
    assert "TZID=Europe/Rome" in text and "BEGIN:VTIMEZONE" in text
    c = parse(text)
    v = c.walk("VEVENT")[0]
    assert str(v["SUMMARY"]) == "Lunch" and v["DTSTART"].dt.utcoffset().total_seconds() == 3600


def test_all_day_is_date_valued_and_end_is_exclusive():
    text = gi.build_series([ev(start={"date": "2026-12-24"}, end={"date": "2026-12-25"})])
    assert "DTSTART;VALUE=DATE:20261224" in text and "DTEND;VALUE=DATE:20261225" in text


def test_no_organizer_no_attendee_properties_attendees_in_text():
    text = gi.build_series([ev(organizer={"email": "boss@example.test", "displayName": "Boss"},
                               attendees=[{"email": "a@example.test", "displayName": "Ann"},
                                          {"email": "room@example.test", "resource": True}],
                               htmlLink="https://calendar.example.test/e1", hangoutLink="https://meet.example.test/x")])
    assert "ORGANIZER" not in text and "ATTENDEE" not in text
    d = str(parse(text).walk("VEVENT")[0]["DESCRIPTION"])
    assert "Ann <a@example.test>" in d and "room@" not in d and "Boss" in d and "meet.example.test" in d


def test_recurring_with_exception_and_cancelled_instance_is_one_resource():
    master = ev(id="r1", iCalUID="r1@google.com", recurrence=["RRULE:FREQ=WEEKLY;BYDAY=FR"],
                start={"dateTime": "2026-11-20T09:00:00+01:00", "timeZone": "Europe/Rome"},
                end={"dateTime": "2026-11-20T10:00:00+01:00", "timeZone": "Europe/Rome"})
    moved = ev(id="r1_20261127T080000Z", iCalUID="r1@google.com", recurringEventId="r1", summary="Moved",
               originalStartTime={"dateTime": "2026-11-27T09:00:00+01:00", "timeZone": "Europe/Rome"},
               start={"dateTime": "2026-11-27T15:00:00+01:00", "timeZone": "Europe/Rome"},
               end={"dateTime": "2026-11-27T16:00:00+01:00", "timeZone": "Europe/Rome"})
    gone = ev(id="r1_20261204T080000Z", recurringEventId="r1", status="cancelled",
              originalStartTime={"dateTime": "2026-12-04T09:00:00+01:00", "timeZone": "Europe/Rome"})
    text = gi.build_series([gone, moved, master])
    c = parse(text)
    vs = list(c.walk("VEVENT"))
    assert len(vs) == 2 and {str(v["UID"]) for v in vs} == {"r1@google.com"}
    m = next(v for v in vs if "RRULE" in v)
    assert m["RRULE"]["FREQ"] == ["WEEKLY"] and "EXDATE" in m
    x = next(v for v in vs if "RECURRENCE-ID" in v)
    assert str(x["SUMMARY"]) == "Moved"
    assert gi.series_id_of(moved) == gi.series_id_of(master) == gi.series_id_of(gone) == "r1"


def test_exception_without_visible_master_is_standalone_with_unique_uid():
    a = ev(id="x_1", recurringEventId="x", iCalUID="x@google.com",
           originalStartTime={"dateTime": "2026-11-27T09:00:00Z"})
    b = ev(id="x_2", recurringEventId="x", iCalUID="x@google.com",
           originalStartTime={"dateTime": "2026-11-28T09:00:00Z"})
    vs = list(parse(gi.build_series([a, b])).walk("VEVENT"))
    assert len({str(v["UID"]) for v in vs}) == 2 and all("RECURRENCE-ID" not in v for v in vs)


def test_cancelled_only_means_delete():
    assert gi.build_series([ev(status="cancelled")]) is None
    assert gi.build_series([]) is None


def test_reminders_become_display_alarms_and_output_is_deterministic():
    e = ev(reminders={"useDefault": False, "overrides": [{"method": "popup", "minutes": 30},
                                                         {"method": "email", "minutes": 1440}]})
    t1, t2 = gi.build_series([e]), gi.build_series([e])
    assert t1 == t2 and gi.digest(t1) == gi.digest(t2)
    alarms = list(parse(t1).walk("VALARM"))
    assert len(alarms) == 2 and all(str(a["ACTION"]) == "DISPLAY" for a in alarms)


def test_unknown_timezone_and_fixed_offset_do_not_crash():
    text = gi.build_series([ev(start={"dateTime": "2026-11-20T12:00:00+05:30", "timeZone": "Not/AZone"},
                               end={"dateTime": "2026-11-20T13:00:00+05:30"})])
    assert "DTSTART" in text


def test_filename_is_stable_and_safe():
    f = gi.filename_for("a/b c")
    assert f == gi.filename_for("a/b c") and f.startswith("g-") and f.endswith(".ics") and "/" not in f


def test_html_description_becomes_plain_text():
    text = gi.build_series([ev(description='Agenda:<br>1. <b>Budget</b><br><a href="https://x.example.test/d">doc</a> &amp; more')])
    d = str(parse(text).walk("VEVENT")[0]["DESCRIPTION"])
    assert "<" not in d and "Budget" in d and "doc (https://x.example.test/d) & more" in d
