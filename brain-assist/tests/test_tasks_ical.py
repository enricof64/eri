# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §36: the iCalendar codec, Task <-> VTODO mapping and recurrence.

Pure functions, no network. The two fixtures are how Apple Reminders and
Tasks.org write a VTODO (fictional content): whatever we do not map must
survive an update untouched.
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fake_caldav import APPLE_REMINDER, TASKS_ORG_SUBTASK

from assist.tasks import ical, recur, vtodo
from assist.tasks.model import Reminder, Task, apply_changes, clean_changes

ROME = ZoneInfo("Europe/Rome")


def test_unfold_escape_roundtrip():
    long = "x" * 100 + "àè" * 30
    c = ical.Component("VTODO")
    c.set_text("SUMMARY", "a, b; c\\d\nriga due")
    c.set_text("DESCRIPTION", long)
    text = ical.serialize(c)
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    back = ical.parse(text)
    assert back.text("SUMMARY") == "a, b; c\\d\nriga due"
    assert back.text("DESCRIPTION") == long


def test_params_with_quotes_and_colons():
    p = ical._split_line('ATTENDEE;CN="Rossi: Mario";ROLE=REQ:mailto:m@example.org')
    assert p.name == "ATTENDEE" and p.param("CN") == "Rossi: Mario"
    assert p.value == "mailto:m@example.org"


def test_tolerant_parser():
    c = ical.parse("BEGIN:VCALENDAR\nBEGIN:VTODO\nSUMMARY:x\nEND:VTODO\nEND:VCALENDAR\nEND:VCALENDAR\n")
    assert c.sub("VTODO").text("SUMMARY") == "x"
    assert ical.parse("").name == "VCALENDAR"


def test_apple_reminder_reads():
    t = vtodo.to_task(ical.parse(APPLE_REMINDER), list_id="L", task_id="a.ics", etag='"1"', tz=ROME)
    assert t.title == "Comprare il latte"
    assert t.notes == "intero, bio\nalmeno 2 litri"
    assert t.due == "2026-10-15" and t.priority == 3 and not t.done
    assert t.position == 731112345
    # absolute alarm read; the location alarm is not a time reminder (skipped, kept)
    assert t.reminders == [Reminder(at="2026-10-15T09:00:00+02:00")]
    assert t.modified == "2026-10-02T09:00:00Z"


def test_tasks_org_subtask_reads():
    t = vtodo.to_task(ical.parse(TASKS_ORG_SUBTASK), list_id="L", task_id="b.ics", etag=None, tz=ROME)
    assert t.labels == ["casa", "lavori"] and t.priority == 2
    assert t.parent_uid == "1234567890123456789"
    assert t.due == "2026-10-20T18:00:00+02:00" and t.rrule == "FREQ=WEEKLY;BYDAY=TU,FR"
    assert t.reminders == [Reminder(before_min=15)]


def test_update_keeps_unknown_properties():
    cal = ical.parse(APPLE_REMINDER)
    t = vtodo.to_task(cal, list_id="L", task_id="a.ics", etag=None, tz=ROME)
    t2 = apply_changes(t, {"title": "Comprare il latte e il pane", "done": True})
    out = ical.serialize(vtodo.apply(cal, t2, ROME, fields={"title", "done"}))
    assert "X-APPLE-STRUCTURED-LOCATION" in out and "X-APPLE-PROXIMITY=ARRIVE" in out
    assert "PRIORITY:1" in out and "DUE;VALUE=DATE:20261015" in out
    back = vtodo.to_task(ical.parse(out), list_id="L", task_id="a.ics", etag=None, tz=ROME)
    assert back.done and back.completed_at and back.title.endswith("pane")
    assert "SEQUENCE:" in out and "LAST-MODIFIED:" in out


def test_reopen_clears_completion():
    cal, _ = vtodo.new_calendar("u1")
    t = Task(id="u1.ics", list_id="L", uid="u1", title="x", done=True, completed_at="2026-10-01T10:00:00Z")
    vtodo.apply(cal, t, ROME)
    assert "STATUS:COMPLETED" in ical.serialize(cal)
    vtodo.apply(cal, apply_changes(t, {"done": False}), ROME, fields={"done"})
    s = ical.serialize(cal)
    assert "STATUS:NEEDS-ACTION" in s and "COMPLETED:" not in s.replace("STATUS:COMPLETED", "")
    assert "PERCENT-COMPLETE" not in s


def test_write_full_task():
    cal, uid = vtodo.new_calendar()
    t = Task(id="", list_id="L", uid=uid, title="Pagare bolletta", notes="luce", due="2026-10-16T18:00:00+02:00",
             priority=3, labels=["casa", "a,b"], parent_uid="P1", rrule="FREQ=MONTHLY",
             reminders=[Reminder(before_min=30), Reminder(at="2026-10-16T09:00:00+02:00")], position=5)
    s = ical.serialize(vtodo.apply(cal, t, ROME))
    assert "DUE;TZID=Europe/Rome:20261016T180000" in s        # recurring: wall-clock time kept
    assert "DTSTART;TZID=Europe/Rome:20261016T180000" in s
    assert "BEGIN:VTIMEZONE" in s and "TZID:Europe/Rome" in s
    assert "CATEGORIES:casa,a\\,b" in s and "RELATED-TO;RELTYPE=PARENT:P1" in s
    assert "TRIGGER;RELATED=END:-PT30M" in s and "TRIGGER;VALUE=DATE-TIME:20261016T070000Z" in s
    back = vtodo.to_task(ical.parse(s), list_id="L", task_id="x", etag=None, tz=ROME)
    assert back.labels == ["casa", "a,b"] and back.reminders == t.reminders
    assert back.due == t.due and back.rrule == "FREQ=MONTHLY" and back.position == 5


def test_non_recurring_time_is_utc():
    cal, uid = vtodo.new_calendar()
    s = ical.serialize(vtodo.apply(cal, Task(id="", list_id="L", uid=uid, title="x",
                                             due="2026-12-01T10:00:00+01:00"), ROME))
    assert "DUE:20261201T090000Z" in s and "VTIMEZONE" not in s


def test_vtimezone_rome_rules():
    vt = vtodo.vtimezone(ROME, 2026)
    rules = {c.name: c.text("RRULE") for c in vt.subs}
    assert rules == {"DAYLIGHT": "FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU",
                     "STANDARD": "FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU"}
    std = next(c for c in vt.subs if c.name == "STANDARD")
    assert std.text("TZOFFSETFROM") == "+0200" and std.text("TZOFFSETTO") == "+0100"
    assert std.text("DTSTART") == "19701025T030000"


def test_priority_mapping():
    assert [vtodo.priority_from_ical(x) for x in ("1", "4", "5", "6", "9", "0", "")] == [3, 3, 2, 1, 1, 0, 0]
    assert [vtodo.priority_to_ical(x) for x in (3, 2, 1, 0)] == ["1", "5", "9", None]


def test_clean_changes_validates():
    ch = clean_changes({"title": "  a   b ", "labels": ["#casa", "Casa", "x,y"], "rrule": "rrule:freq=weekly",
                        "due": "2026-10-16T18:00", "reminders": [{"before_min": 10}]}, ROME, create=True)
    assert ch["title"] == "a b" and ch["labels"] == ["casa", "x y"]
    assert ch["rrule"] == "FREQ=WEEKLY" and ch["due"] == "2026-10-16T18:00:00+02:00"
    import pytest
    from assist.errors import ApiError
    for bad in ({"title": ""}, {"title": "x", "priority": 7}, {"title": "x", "rrule": "EVERY DAY"},
                {"title": "x", "due": "domani"}, {"title": "x", "reminders": [{"x": 1}]}):
        with pytest.raises(ApiError):
            clean_changes(bad, ROME, create=True)


# ── recurrence (twin of Recurrence.kt on the phone) ─────────────────────────

def test_next_due_basic():
    assert recur.next_due(date(2026, 10, 16), "FREQ=DAILY") == date(2026, 10, 17)
    assert recur.next_due(date(2026, 10, 16), "FREQ=DAILY;INTERVAL=3") == date(2026, 10, 19)
    assert recur.next_due(date(2026, 1, 31), "FREQ=MONTHLY") == date(2026, 2, 28)
    assert recur.next_due(date(2026, 10, 16), "FREQ=YEARLY") == date(2027, 10, 16)
    assert recur.next_due(date(2024, 2, 29), "FREQ=YEARLY") == date(2025, 2, 28)


def test_next_due_weekly_byday():
    # Fri 16 Oct → Tue 20 (TU,FR), Tue 20 → Fri 23
    assert recur.next_due(date(2026, 10, 16), "FREQ=WEEKLY;BYDAY=TU,FR") == date(2026, 10, 20)
    assert recur.next_due(date(2026, 10, 20), "FREQ=WEEKLY;BYDAY=TU,FR") == date(2026, 10, 23)
    assert recur.next_due(date(2026, 10, 16), "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO") == date(2026, 10, 26)


def test_next_due_monthly_nth_weekday():
    assert recur.next_due(date(2026, 10, 13), "FREQ=MONTHLY;BYDAY=2TU") == date(2026, 11, 10)
    assert recur.next_due(date(2026, 10, 30), "FREQ=MONTHLY;BYDAY=-1FR") == date(2026, 11, 27)
    assert recur.next_due(date(2026, 10, 31), "FREQ=MONTHLY;BYMONTHDAY=-1") == date(2026, 11, 30)


def test_next_due_keeps_time_and_skips_past():
    due = datetime(2026, 10, 1, 18, 0, tzinfo=ROME)
    nxt = recur.next_due(due, "FREQ=DAILY", after=date(2026, 10, 13))
    assert nxt == datetime(2026, 10, 14, 18, 0, tzinfo=ROME)


def test_series_end():
    assert recur.next_due(date(2026, 10, 16), "FREQ=DAILY;COUNT=1") is None
    assert recur.next_due(date(2026, 10, 16), "FREQ=DAILY;UNTIL=20261016T000000Z") is None
    assert recur.advance_rule("FREQ=DAILY;COUNT=3") == "FREQ=DAILY;COUNT=2"
    assert recur.advance_rule("FREQ=DAILY") == "FREQ=DAILY"
