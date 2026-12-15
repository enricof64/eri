# SPDX-License-Identifier: MPL-2.0
"""«Mostra come: Libero»: TRANSP:TRANSPARENT is read on every event and written only when asked."""
from datetime import datetime, timezone

import conftest  # noqa: F401  (puts the service on sys.path)
from brain_api import calendar as srv


class Prop:
    def __init__(self, dt=None, text=None):
        self.dt, self.text = dt, text

    def __str__(self):
        return self.text if self.text is not None else str(self.dt)


class Comp(dict):
    pass


def comp(transp=None):
    c = Comp(UID="u1", SUMMARY="x", DTSTART=Prop(dt=datetime(2026, 11, 19, 10, tzinfo=timezone.utc)),
             DTEND=Prop(dt=datetime(2026, 11, 19, 11, tzinfo=timezone.utc)))
    if transp:
        c["TRANSP"] = transp
    return c


def test_norm_reads_transparency():
    assert srv._cal_norm_vevent(comp("TRANSPARENT"), "cal")["transparent"] is True
    assert srv._cal_norm_vevent(comp("OPAQUE"), "cal")["transparent"] is False
    assert srv._cal_norm_vevent(comp(), "cal")["transparent"] is False


def test_create_writes_transp_only_when_free(monkeypatch):
    saved = []

    class Ev:
        icalendar_component = comp()

    class Cal:
        name = "Personal"

        def save_event(self, **kw):
            saved.append(kw)
            return Ev()

    monkeypatch.setattr(srv, "_cal_pick_calendar", lambda u, n: Cal())
    monkeypatch.setattr(srv, "swr_invalidate", lambda *a, **k: None)
    monkeypatch.setattr(srv, "norm_user", lambda u: u)
    from brain_api.models import CalendarEventCreate
    srv.calendar_create_event(CalendarEventCreate(summary="a", start="2026-11-19T10:30:00+01:00", user_id="erin"))
    srv.calendar_create_event(CalendarEventCreate(summary="b", start="2026-11-19T10:30:00+01:00", user_id="erin", transparent=True))
    assert "transp" not in saved[0] and saved[1]["transp"] == "TRANSPARENT"
    assert saved[1]["dtstart"].utcoffset().total_seconds() == 3600          # the offset survives


def _create_with(monkeypatch, exc):
    class Cal:
        name = "Subscribed"

        def save_event(self, **kw):
            raise exc

    monkeypatch.setattr(srv, "_cal_pick_calendar", lambda u, n: Cal())
    monkeypatch.setattr(srv, "norm_user", lambda u: u)
    from brain_api.models import CalendarEventCreate
    try:
        srv.calendar_create_event(CalendarEventCreate(summary="a", start="2026-11-19T10:30:00+01:00", user_id="erin"))
    except srv.HTTPException as e:
        return e
    raise AssertionError("no error")


def test_refused_write_is_a_named_conflict_not_a_bare_500(monkeypatch):
    class AuthorizationError(Exception):            # python-caldav's refusal, by name (the package is not needed here)
        pass

    class PutError(Exception):
        pass

    for exc in (AuthorizationError("PUT refused"), PutError("403 Forbidden"), Exception("405 Method Not Allowed")):
        e = _create_with(monkeypatch, exc)
        assert e.status_code == 409 and e.headers["X-Error-Code"] == "calendar.read_only", exc
        assert "Subscribed" in e.detail
    e = _create_with(monkeypatch, RuntimeError("connection reset"))
    assert e.status_code == 502 and e.headers["X-Error-Code"] == "calendar.write_failed"


def test_create_passes_a_restricted_rrule_and_rejects_others(monkeypatch):
    saved = []

    class Ev:
        icalendar_component = comp()

    class Cal:
        name = "Personal"

        def save_event(self, **kw):
            saved.append(kw)
            return Ev()

    monkeypatch.setattr(srv, "_cal_pick_calendar", lambda u, n: Cal())
    monkeypatch.setattr(srv, "swr_invalidate", lambda *a, **k: None)
    monkeypatch.setattr(srv, "norm_user", lambda u: u)
    from brain_api.models import CalendarEventCreate
    srv.calendar_create_event(CalendarEventCreate(summary="a", start="2027-03-12", all_day=True, user_id="erin", rrule="FREQ=YEARLY"))
    srv.calendar_create_event(CalendarEventCreate(summary="b", start="2027-03-12", all_day=True, user_id="erin", rrule="FREQ=WEEKLY;INTERVAL=2"))
    srv.calendar_create_event(CalendarEventCreate(summary="c", start="2027-03-12", all_day=True, user_id="erin"))
    assert saved[0]["rrule"] == {"FREQ": "YEARLY"} and saved[1]["rrule"] == {"FREQ": "WEEKLY", "INTERVAL": "2"} and "rrule" not in saved[2]
    import pytest
    for bad in ("FREQ=SECONDLY", "FREQ=YEARLY;BYDAY=MO", "DROP", "FREQ=YEARLY\nX:1"):
        with pytest.raises(Exception):
            CalendarEventCreate(summary="d", start="2027-03-12", user_id="erin", rrule=bad)


def test_a_refused_update_is_a_named_conflict_too(monkeypatch):
    class AuthorizationError(Exception):
        pass

    class Writable(Comp):
        def add(self, k, v):
            self[k] = Prop(text=str(v))

    class Ev:
        icalendar_component = Writable(UID="u1", SUMMARY="x", DTSTART=Prop(dt=datetime(2026, 11, 19, 10, tzinfo=timezone.utc)))

        def save(self):
            raise AuthorizationError("PUT refused")

    class Cal:
        name = "Subscribed"

    monkeypatch.setattr(srv, "_cal_find_event", lambda uid, user: (Ev(), Cal()))
    monkeypatch.setattr(srv, "norm_user", lambda u: u)
    from brain_api.models import CalendarEventUpdate
    try:
        srv.calendar_update_event("u1", CalendarEventUpdate(start="2026-11-20T20:00+01:00", user_id="erin"))
    except srv.HTTPException as e:
        assert e.status_code == 409 and e.headers["X-Error-Code"] == "calendar.read_only"
    else:
        raise AssertionError("no error")
