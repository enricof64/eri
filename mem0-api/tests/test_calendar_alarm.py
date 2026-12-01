# SPDX-License-Identifier: AGPL-3.0-only
"""Calendar events with an alarm (ERI Health therapy reminders): the VALARM
is added to the event just created; a server that refuses it keeps the event."""
import sys
import types
from datetime import timedelta

from conftest import srv


class FakeAlarm(dict):
    def add(self, k, v):
        self[k] = v


class Comp:
    def __init__(self):
        self.subs = []

    def add_component(self, c):
        self.subs.append(c)


class Ev:
    def __init__(self, fail=False):
        self.saved, self.fail = 0, fail

    def save(self):
        if self.fail:
            raise RuntimeError("server says no")
        self.saved += 1


def test_alarm_added_and_saved(monkeypatch):
    monkeypatch.setitem(sys.modules, "icalendar", types.SimpleNamespace(Alarm=FakeAlarm))
    comp, ev = Comp(), Ev()
    assert srv._cal_add_alarm(ev, comp, "💊 Amoxicillina 1 g", 0) is True
    a = comp.subs[0]
    assert a["ACTION"] == "DISPLAY" and a["TRIGGER"] == timedelta(0) and ev.saved == 1
    assert srv._cal_add_alarm(Ev(), Comp(), "x", 15) is True


def test_alarm_failure_keeps_the_event(monkeypatch):
    monkeypatch.setitem(sys.modules, "icalendar", types.SimpleNamespace(Alarm=FakeAlarm))
    assert srv._cal_add_alarm(Ev(fail=True), Comp(), "x", 0) is False


def test_alarm_field_is_optional_and_bounded():
    m = srv.CalendarEventCreate(summary="x", start="2026-10-13T20:00", user_id="alice")
    assert m.alarm_minutes is None
    assert srv.CalendarEventCreate(summary="x", start="2026-10-13T20:00", alarm_minutes=0).alarm_minutes == 0
    import pytest
    with pytest.raises(Exception):
        srv.CalendarEventCreate(summary="x", start="2026-10-13T20:00", alarm_minutes=-5)
