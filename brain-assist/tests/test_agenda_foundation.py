# SPDX-License-Identifier: MPL-2.0
"""Agenda foundation (SPEC 951): the calendar client (UID, owner-named calendars, the service credential acting for a
person), the `.ics` writer and the availability engine (DST, buffers, all-day, transparent, floating, (owner, name))."""
import asyncio
import json
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest

from assist import brain
from assist.agenda import availability as av
from assist.agenda import ics, slots
from assist.errors import ApiError
from assist.tasks import ical

UTC = timezone.utc
PARIS = ZoneInfo("Europe/Paris")


def run(c):
    return asyncio.run(c)


# ── the calendar client: the service credential acts for the named person ───

def test_create_for_a_person_carries_the_service_bearer_and_that_persons_id(fake):
    seen = []
    fake.routes["POST mem0/v1/calendar/events"] = lambda req: (seen.append(req), httpx.Response(200, json={"uid": "book-0123456789ab"}))[1]
    run(brain.calendar_create("erin", {"summary": "Booking: Intro", "start": "2026-12-21T10:00:00Z",
                                       "uid": "book-0123456789ab", "calendar": "Bookings", "calendar_owner": "erin"}))
    req = seen[0]
    body = json.loads(req.content)
    assert req.headers["Authorization"] == "Bearer svc"                    # the service credential, nothing a visitor sent
    assert "X-Brain-Space" not in req.headers                            # a person's agenda is never a work-space call
    assert body["user_id"] == "erin" and body["uid"] == "book-0123456789ab" and body["calendar_owner"] == "erin"


def test_a_taken_uid_surfaces_as_a_coded_error(fake):
    fake.routes["POST mem0/v1/calendar/events"] = lambda req: httpx.Response(
        409, json={"detail": "x"}, headers={"X-Error-Code": "calendar.uid_exists"})
    with pytest.raises(ApiError) as e:
        run(brain.calendar_create("erin", {"summary": "a", "start": "2026-12-21", "uid": "book-0123456789ab"}))
    assert e.value.upstream_code == "calendar.uid_exists"


def test_events_can_be_narrowed_to_one_calendar_of_one_agenda(fake):
    seen = []
    fake.routes["GET mem0/v1/calendar/events"] = lambda req: (seen.append(dict(req.url.params)), httpx.Response(200, json={"events": []}))[1]
    run(brain.calendar_events("erin", "2026-12-21", "2026-12-22", calendar="Work", calendar_owner="family"))
    run(brain.calendar_events("erin", "2026-12-21"))
    assert seen[0]["calendar"] == "Work" and seen[0]["calendar_owner"] == "family" and seen[0]["user_id"] == "erin"
    assert "calendar" not in seen[1] and "calendar_owner" not in seen[1]


def test_get_one_event_by_uid(fake):
    fake.routes["GET mem0/v1/calendar/events/book-0123456789ab"] = lambda req: httpx.Response(200, json={"uid": "book-0123456789ab"})
    assert run(brain.calendar_get("erin", "book-0123456789ab"))["uid"] == "book-0123456789ab"
    with pytest.raises(ApiError):
        run(brain.calendar_get("erin", "nope-0123456789"))                  # unrouted: the fake answers 404


# ── slots.busy_of: transparent is opt-in, the default is unchanged ───────────

EVS = [{"start": "2026-12-21T09:00:00+01:00", "end": "2026-12-21T10:00:00+01:00", "transparent": True},
       {"start": "2026-12-21T11:00:00+01:00", "end": "2026-12-21T12:00:00+01:00"}]


def test_busy_of_default_is_unchanged_and_transparent_can_be_honoured():
    assert len(slots.busy_of(EVS, PARIS)) == 2                              # historical: «Free» events still block
    assert len(slots.busy_of(EVS, PARIS, honor_transparent=True)) == 1


def test_busy_of_all_day_blocking_is_opt_in():
    evs = [{"start": "2026-12-24", "end": "2026-12-26", "all_day": True}, {"start": "2026-12-28", "end": "", "all_day": True, "transparent": True}]
    assert slots.busy_of(evs, PARIS) == []                                  # historical: all-day events never block
    got = slots.busy_of(evs, PARIS, all_day_blocks=True)
    assert got == [(datetime(2026, 12, 24, tzinfo=PARIS), datetime(2026, 12, 26, tzinfo=PARIS)),
                   (datetime(2026, 12, 28, tzinfo=PARIS), datetime(2026, 12, 29, tzinfo=PARIS))]
    assert len(slots.busy_of(evs, PARIS, honor_transparent=True, all_day_blocks=True)) == 1       # «Free» all-day: no


# ── the .ics writer ─────────────────────────────────────────────────────────

NOW = datetime(2026, 12, 19, 8, 0, tzinfo=UTC)
START = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


def make(**kw):
    base = dict(uid="book-0123456789ab", summary="Intro call", start=START, end=START + timedelta(minutes=30), now=NOW)
    base.update(kw)
    return ics.event_ics(**base)


def test_ics_golden():
    assert make(location="Room 1, Floor 2", description="Line one\nLine; two", url="https://book.example.org/b/m/tok",
                sequence=2) == (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//ERI//Agenda//EN\r\nCALSCALE:GREGORIAN\r\nMETHOD:PUBLISH\r\n"
        "BEGIN:VEVENT\r\nUID:book-0123456789ab\r\nDTSTAMP:20261219T080000Z\r\nSEQUENCE:2\r\n"
        "DTSTART:20261221T090000Z\r\nDTEND:20261221T093000Z\r\nSUMMARY:Intro call\r\n"
        "LOCATION:Room 1\\, Floor 2\r\nDESCRIPTION:Line one\\nLine\\; two\r\nURL:https://book.example.org/b/m/tok\r\n"
        "STATUS:CONFIRMED\r\nTRANSP:OPAQUE\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


def test_ics_parses_back_with_the_task_store_parser():
    cal = ical.parse(make(summary="A, B; C\nD", sequence=3, status="CANCELLED"))
    ev = cal.sub("VEVENT")
    assert ev.text("UID") == "book-0123456789ab" and ev.text("SUMMARY") == "A, B; C\nD"
    assert ev.text("SEQUENCE") == "3" and ev.text("STATUS") == "CANCELLED" and cal.text("METHOD") == "PUBLISH"


def test_ics_folds_long_lines_at_75_octets_and_never_inside_a_character():
    out = make(summary="é" * 150, description="x" * 400)
    assert all(len(line.encode()) <= 75 for line in out.split("\r\n"))
    assert ical.parse(out).sub("VEVENT").text("SUMMARY") == "é" * 150
    assert out.count("\n") == out.count("\r\n")                              # CRLF only


def test_ics_all_day_uses_dates_with_an_exclusive_end():
    out = make(start=date(2026, 12, 24), end=date(2026, 12, 25))
    assert "DTSTART;VALUE=DATE:20261224" in out and "DTEND;VALUE=DATE:20261225" in out


def test_ics_strips_control_characters_and_refuses_injection():
    out = make(summary="a\x00b\x07c\x1bd", location="x\r\nATTENDEE:mailto:evil@example.org")
    assert "\x00" not in out and "\x07" not in out and "\r\nATTENDEE" not in out
    assert ical.parse(out).sub("VEVENT").text("LOCATION") == "x\nATTENDEE:mailto:evil@example.org"       # data, not a property


@pytest.mark.parametrize("kw", [dict(uid="short"), dict(uid="bad uid with spaces!"), dict(method="PUT"), dict(status="DONE"),
                                dict(url="javascript:alert(1)"), dict(url="https://x.example\r\nX:1"),
                                dict(method="REQUEST"), dict(organizer="not-an-address", method="REQUEST"),
                                dict(attendees=["a@b.example\r\nBCC:z@z.example"], organizer="o@example.org"),
                                dict(end=START - timedelta(hours=1)), dict(start=datetime(2026, 12, 21, 9, 0))])
def test_ics_refuses_bad_input(kw):
    with pytest.raises(ValueError):
        make(**kw)


def test_ics_request_and_cancel_carry_organizer_and_attendee():
    out = make(method="REQUEST", organizer="owner@example.org", organizer_name="Owner", attendees=["visitor@example.org"])
    assert 'ORGANIZER;CN="Owner":mailto:owner@example.org' in out and "ATTENDEE;PARTSTAT=ACCEPTED:mailto:visitor@example.org" in out
    assert "METHOD:REQUEST" in out and "METHOD:CANCEL" in make(method="CANCEL", organizer="owner@example.org", status="CANCELLED")


# ── availability ────────────────────────────────────────────────────────────

W = {d: [(time(9, 0), time(12, 0))] for d in range(5)}                       # Mon-Fri 09-12
MON = date(2026, 12, 21)                                                     # a Monday
LONG_AGO = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)


def rules(**kw):
    base = dict(tz="Europe/Paris", weekly=W, duration_min=30, step_min=30)
    base.update(kw)
    return av.Rules(**base)


def local(starts, tz="Europe/Paris"):
    return [s.astimezone(ZoneInfo(tz)).strftime("%H:%M") for s in starts]


def starts(r, busy=(), now=LONG_AGO, first=MON, last=None, **kw):
    return av.available_starts(r, busy, now, first, last or first, **kw)


def test_plain_day_gives_the_grid():
    assert local(starts(rules())) == ["09:00", "09:30", "10:00", "10:30", "11:00", "11:30"]
    assert starts(rules(), first=date(2026, 12, 26), last=date(2026, 12, 27)) == []          # the weekend


def test_duration_must_fit_and_step_sets_the_grid():
    assert local(starts(rules(duration_min=60, step_min=60))) == ["09:00", "10:00", "11:00"]
    assert local(starts(rules(duration_min=45, step_min=15)))[-1] == "11:15"


def test_busy_blocks_and_buffers_widen_the_block():
    busy = [(datetime(2026, 12, 21, 9, 30, tzinfo=UTC), datetime(2026, 12, 21, 10, 0, tzinfo=UTC))]   # 10:30-11:00 Paris
    assert "10:30" not in local(starts(rules(), busy)) and "10:00" in local(starts(rules(), busy))
    got = local(starts(rules(buffer_before_min=15, buffer_after_min=15), busy))
    assert "10:00" not in got and "10:30" not in got and "11:00" not in got and "09:30" in got and "11:30" in got


def test_min_notice_boundary_and_horizon():
    now = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)                                  # 09:00 Paris
    assert local(starts(rules(min_notice_min=60), now=now))[0] == "10:00"          # exactly now+notice is allowed
    assert local(starts(rules(min_notice_min=61), now=now))[0] == "10:30"
    assert starts(rules(horizon_days=1), now=now - timedelta(days=3)) == []        # the day is beyond the horizon


def test_owner_hours_are_the_owners_local_day_not_utc():
    tokyo = rules(tz="Asia/Tokyo", weekly={0: [(time(9, 0), time(10, 0))]})
    got = starts(tokyo, first=MON, last=MON)
    assert [s.isoformat() for s in got] == ["2026-12-21T00:00:00+00:00", "2026-12-21T00:30:00+00:00"]       # Monday 09:00 JST = Sunday-ish UTC


def test_overrides_replace_extend_and_close_days():
    r = rules(replace={MON: []}, extra={MON + timedelta(days=1): [(time(15, 0), time(16, 0))]})
    assert starts(r) == []                                                           # day off
    assert local(starts(r, first=MON + timedelta(days=1)))[-2:] == ["15:00", "15:30"]  # the weekly hours PLUS the extra hour
    r2 = rules(replace={MON: [(time(14, 0), time(15, 0))]})
    assert local(starts(r2)) == ["14:00", "14:30"]


def test_max_per_day_counts_bookings_already_held():
    assert starts(rules(max_per_day=2), per_day={MON: 2}) == []
    assert starts(rules(max_per_day=2), per_day={MON: 1}) != []


YEAR = dict(now=datetime(2026, 1, 1, tzinfo=UTC))


def test_spring_forward_window_has_its_real_length():
    day = date(2026, 3, 29)                                                          # 02:00 -> 03:00 in Paris
    r = rules(weekly={6: [(time(1, 0), time(4, 0))]}, horizon_days=366)
    assert local(starts(r, first=day, **YEAR)) == ["01:00", "01:30", "03:00", "03:30"]      # 2 real hours, no phantom 02:xx slot


def test_a_start_inside_the_gap_lands_on_the_first_real_instant():
    r = rules(weekly={6: [(time(2, 30), time(4, 0))]}, horizon_days=366)
    assert local(starts(r, first=date(2026, 3, 29), **YEAR)) == ["03:30"]


def test_fall_back_window_has_the_repeated_hour():
    day = date(2026, 10, 25)                                                         # 03:00 -> 02:00 in Paris
    r = rules(weekly={6: [(time(1, 0), time(4, 0))]}, horizon_days=366)
    got = starts(r, first=day, **YEAR)
    assert len(got) == 8                                                             # 4 real hours of 30 minutes
    assert got[0].isoformat() == "2026-10-24T23:00:00+00:00" and got[-1].isoformat() == "2026-10-25T02:30:00+00:00"


def test_a_window_ending_at_midnight_runs_to_the_end_of_the_local_day():
    r = rules(weekly={0: [(time(23, 0), time(0, 0))]})
    assert local(starts(r)) == ["23:00", "23:30"]
    nxt = [(datetime(2026, 12, 21, 23, 0, tzinfo=UTC), datetime(2026, 12, 21, 23, 30, tzinfo=UTC))]   # 00:00-00:30 next day
    assert local(starts(rules(weekly={0: [(time(23, 0), time(0, 0))]}, buffer_after_min=30), nxt)) == ["23:00"]


def test_is_offered_rejects_off_grid_and_busy_starts():
    r = rules()
    ok = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)                                    # 09:00 Paris
    assert av.is_offered(r, [], LONG_AGO, ok)
    assert not av.is_offered(r, [], LONG_AGO, ok + timedelta(minutes=7))             # off the grid
    assert not av.is_offered(r, [(ok, ok + timedelta(minutes=30))], LONG_AGO, ok)    # taken
    assert not av.is_offered(r, [], LONG_AGO, datetime(2026, 12, 21, 8, 0))          # no zone


def test_bad_rules_and_ranges_are_refused():
    for kw in (dict(tz="Mars/Base"), dict(tz=""), dict(tz="../etc/passwd"), dict(duration_min=1), dict(step_min=0),
               dict(horizon_days=0), dict(max_per_day=0), dict(buffer_before_min=-1)):
        with pytest.raises(ValueError):
            starts(rules(**kw))
    with pytest.raises(ValueError):
        starts(rules(), first=MON, last=MON + timedelta(days=90))
    with pytest.raises(ValueError):
        av.available_starts(rules(), [], datetime(2026, 12, 1), MON, MON)            # naive now


# ── the busy set ────────────────────────────────────────────────────────────

def ev(start, end, **kw):
    return {"start": start, "end": end, "owner": "erin", "calendar": "Personal", **kw}


def test_transparent_never_blocks_and_opaque_allday_blocks_the_whole_local_day():
    b = av.busy_intervals([ev("2026-12-21T10:00:00+01:00", "2026-12-21T11:00:00+01:00", transparent=True),
                           ev("2026-12-22", "2026-12-23", all_day=True),
                           ev("2026-12-24", "2026-12-24", all_day=True),                  # malformed end: still one day
                           ev("2026-12-25", "2026-12-26", all_day=True, transparent=True)], "Europe/Paris")
    assert b == [(datetime(2026, 12, 21, 23, 0, tzinfo=UTC), datetime(2026, 12, 22, 23, 0, tzinfo=UTC)),
                 (datetime(2026, 12, 23, 23, 0, tzinfo=UTC), datetime(2026, 12, 24, 23, 0, tzinfo=UTC))]
    got = starts(rules(), b, first=date(2026, 12, 22))
    assert got == [] and starts(rules(), b, first=date(2026, 12, 23)) != []


def test_a_floating_event_is_read_in_the_owner_zone_and_a_missing_end_is_an_hour():
    b = av.busy_intervals([ev("2026-12-21T10:00:00", "2026-12-21T10:30:00"), ev("2026-12-21T14:00:00+00:00", "")],
                          "Europe/Paris")
    assert b[0] == (datetime(2026, 12, 21, 9, 0, tzinfo=UTC), datetime(2026, 12, 21, 9, 30, tzinfo=UTC))
    assert b[1][1] - b[1][0] == timedelta(hours=1)


def test_calendars_are_selected_by_owner_and_name_never_by_name_alone():
    events = [ev("2026-12-21T10:00:00+01:00", "2026-12-21T11:00:00+01:00", owner="erin", calendar="Work"),
              ev("2026-12-21T14:00:00+01:00", "2026-12-21T15:00:00+01:00", owner="family", calendar="Work"),
              ev("2026-12-21T16:00:00+01:00", "2026-12-21T17:00:00+01:00", owner="erin", calendar="Holidays")]
    mine = av.busy_intervals(events, "Europe/Paris", calendars={("erin", "Work")})
    assert len(mine) == 1 and mine[0][0].hour == 9                                    # the family «Work» does not count
    assert len(av.busy_intervals(events, "Europe/Paris")) == 3
    assert len(av.busy_intervals(events, "Europe/Paris", ignore={("erin", "Holidays")})) == 2
    assert av.busy_intervals([{"start": "2026-12-21T10:00:00Z", "end": "2026-12-21T11:00:00Z"}], "UTC",
                             calendars={("erin", "Work")}) == []                      # an unlabelled event is not «ticked»


def test_merge_joins_touching_and_overlapping_intervals():
    a, b, c = (datetime(2026, 12, 21, h, 0, tzinfo=UTC) for h in (9, 10, 11))
    assert av.merge([(b, c), (a, b), (a, b)]) == [(a, c)]
