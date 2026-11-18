"""«Mostra come: Libero»: TRANSP:TRANSPARENT is read on every event and written only when asked."""
from datetime import datetime, timezone

import conftest  # noqa: F401  (puts the service on sys.path)
from mem0api import calendar as srv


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
    from mem0api.models import CalendarEventCreate
    srv.calendar_create_event(CalendarEventCreate(summary="a", start="2026-11-19T10:30:00+01:00", user_id="erin"))
    srv.calendar_create_event(CalendarEventCreate(summary="b", start="2026-11-19T10:30:00+01:00", user_id="erin", transparent=True))
    assert "transp" not in saved[0] and saved[1]["transp"] == "TRANSPARENT"
    assert saved[1]["dtstart"].utcoffset().total_seconds() == 3600          # the offset survives
