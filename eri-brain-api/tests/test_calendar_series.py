# SPDX-License-Identifier: MPL-2.0
"""PATCH /v1/calendar/events/{uid}: `transparent`, `rrule`, `scope` and `recurrence_id` reach the native calendar as sent, and are refused
(not dropped) on the suite-server backend. The editor's repeat rules (weekdays, an end date) pass the model."""
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

import conftest  # noqa: F401  (puts the service on sys.path)
from brain_api import calendar as srv
from brain_api.models import CalendarEventCreate, CalendarEventUpdate


@pytest.fixture
def pim(monkeypatch):
    seen = []
    monkeypatch.setenv("CALENDAR_BACKEND", "pim")
    monkeypatch.setattr(srv._pim, "call_sync", lambda actor, method, path, params=None, body=None: seen.append((method, path, body)) or {"uid": "u1"})
    monkeypatch.setattr(srv, "_actor", lambda: object())
    monkeypatch.setattr(srv, "swr_invalidate", lambda *a, **k: None)
    monkeypatch.setattr(srv, "norm_user", lambda u: u or "erin")
    return seen


def test_one_occurrence_edit_goes_through_with_its_scope_and_id(pim):
    srv.calendar_update_event("u1", CalendarEventUpdate(user_id="erin", scope="this", recurrence_id="2027-03-08T09:00:00Z",
                                                        start="2027-03-08T11:00:00Z", transparent=True))
    (m, path, body), = pim
    assert (m, path) == ("PATCH", "/v1/calendar/events/u1")
    assert body["scope"] == "this" and body["recurrence_id"] == "2027-03-08T09:00:00Z" and body["transparent"] is True


def test_a_rule_replaces_and_an_empty_one_removes(pim):
    srv.calendar_update_event("u1", CalendarEventUpdate(user_id="erin", rrule="FREQ=WEEKLY;BYDAY=MO,WE;UNTIL=20270331"))
    srv.calendar_update_event("u1", CalendarEventUpdate(user_id="erin", rrule=""))
    assert pim[0][2]["rrule"] == "FREQ=WEEKLY;BYDAY=MO,WE;UNTIL=20270331" and pim[1][2]["rrule"] == ""


@pytest.mark.parametrize("rule", ["FREQ=SECONDLY", "FREQ=DAILY;X=1", "FREQ=WEEKLY;BYDAY=XX", "DAILY", "FREQ=DAILY;COUNT=1234"])
def test_a_rule_the_calendar_does_not_write_is_refused_by_the_model(rule):
    with pytest.raises(ValidationError):
        CalendarEventUpdate(rrule=rule)
    with pytest.raises(ValidationError):
        CalendarEventCreate(summary="x", start="2027-03-01", rrule=rule)


@pytest.mark.parametrize("kw", [{"transparent": True}, {"rrule": "FREQ=DAILY"}, {"rrule": ""}, {"scope": "this", "recurrence_id": "2027-03-08"}])
def test_the_suite_server_never_gets_a_series_edit(monkeypatch, kw):
    monkeypatch.delenv("CALENDAR_BACKEND", raising=False)
    monkeypatch.setattr(srv, "_cal_find_event", lambda *a, **k: pytest.fail("the suite server was reached"))
    with pytest.raises(HTTPException) as e:
        srv.calendar_update_event("u1", CalendarEventUpdate(**kw))
    assert e.value.status_code == 422 and e.value.headers["X-Error-Code"] == "calendar.series_edit_needs_native"


def test_weekdays_and_end_dates_on_create_need_the_native_calendar(monkeypatch):
    monkeypatch.delenv("CALENDAR_BACKEND", raising=False)
    monkeypatch.setattr(srv, "_cal_pick_calendar", lambda *a, **k: pytest.fail("the suite server was reached"))
    with pytest.raises(HTTPException) as e:
        srv.calendar_create_event(CalendarEventCreate(summary="x", start="2027-03-01", rrule="FREQ=WEEKLY;BYDAY=MO"))
    assert e.value.headers["X-Error-Code"] == "calendar.rrule_needs_native"
