# SPDX-License-Identifier: MPL-2.0
"""/v1/calendar guests: `attendees`, `linked_people`, `send_invitations`, `organizer` reach the native calendar as sent, and are refused
(not silently dropped) where the calendar is the suite server, which would schedule by itself. Invented addresses."""
import pytest
from fastapi import HTTPException

import conftest  # noqa: F401  (puts the service on sys.path)
from brain_api import calendar as srv
from brain_api.models import CalendarEventCreate, CalendarEventUpdate


@pytest.fixture
def pim(monkeypatch):
    seen = []

    def call_sync(actor, method, path, params=None, body=None):
        seen.append((method, path, body))
        return {"uid": "u1", "attendees": [], "send_invitations": bool((body or {}).get("send_invitations"))}

    monkeypatch.setenv("CALENDAR_BACKEND", "pim")
    monkeypatch.setattr(srv._pim, "call_sync", call_sync)
    monkeypatch.setattr(srv, "_actor", lambda: object())
    monkeypatch.setattr(srv, "swr_invalidate", lambda *a, **k: None)
    monkeypatch.setattr(srv, "norm_user", lambda u: u or "erin")
    return seen


def test_create_sends_guests_linked_people_and_the_flag_as_they_are(pim):
    req = CalendarEventCreate(summary="Review", start="2027-03-02T10:00:00Z", user_id="erin", organizer="erin@home.example.test",
                              attendees=[{"email": "ada@home.example.test", "name": "Ada"}, {"email": "ben@home.example.test"}],
                              linked_people=[{"id": 4, "name": "Dora"}], send_invitations=True)
    out = srv.calendar_create_event(req)
    (method, path, body), = pim
    assert (method, path) == ("POST", "/v1/calendar/events")
    assert body["attendees"] == [{"email": "ada@home.example.test", "name": "Ada"}, {"email": "ben@home.example.test"}]
    assert body["linked_people"] == [{"id": 4, "name": "Dora"}]
    assert body["send_invitations"] is True and body["organizer"] == "erin@home.example.test"
    assert out["send_invitations"] is True


def test_nothing_is_added_to_a_write_that_names_no_guests(pim):
    srv.calendar_create_event(CalendarEventCreate(summary="Solo", start="2027-03-02T10:00:00Z", user_id="erin"))
    srv.calendar_update_event("u1", CalendarEventUpdate(summary="Solo 2", user_id="erin"))
    for _, _, body in pim:
        assert not {"attendees", "linked_people", "send_invitations", "organizer"} & set(body)


def test_update_replaces_or_clears_and_the_flag_alone_is_enough(pim):
    srv.calendar_update_event("u1", CalendarEventUpdate(user_id="erin", attendees=[]))
    srv.calendar_update_event("u1", CalendarEventUpdate(user_id="erin", send_invitations=True))
    assert pim[0][2]["attendees"] == [] and "send_invitations" not in pim[0][2]
    assert pim[1][2]["send_invitations"] is True and "attendees" not in pim[1][2]


@pytest.mark.parametrize("make", [
    lambda: srv.calendar_create_event(CalendarEventCreate(summary="x", start="2027-03-02T10:00:00Z", attendees=[{"email": "a@b.example"}])),
    lambda: srv.calendar_create_event(CalendarEventCreate(summary="x", start="2027-03-02T10:00:00Z", linked_people=[{"id": 1}])),
    lambda: srv.calendar_create_event(CalendarEventCreate(summary="x", start="2027-03-02T10:00:00Z", send_invitations=True)),
    lambda: srv.calendar_update_event("u1", CalendarEventUpdate(attendees=[{"email": "a@b.example"}])),
    lambda: srv.calendar_update_event("u1", CalendarEventUpdate(send_invitations=True)),
])
def test_the_suite_server_never_gets_guests(monkeypatch, make):
    monkeypatch.delenv("CALENDAR_BACKEND", raising=False)
    monkeypatch.setattr(srv, "_cal_pick_calendar", lambda *a, **k: pytest.fail("the suite server was reached"))
    monkeypatch.setattr(srv, "_cal_find_event", lambda *a, **k: pytest.fail("the suite server was reached"))
    with pytest.raises(HTTPException) as e:
        make()
    assert e.value.status_code == 422 and e.value.headers["X-Error-Code"] == "calendar.guests_need_native"
