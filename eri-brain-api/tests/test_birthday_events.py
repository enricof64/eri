# SPDX-License-Identifier: MPL-2.0
"""The yearly birthday event of a contact who asked for a reminder: idempotent, replaced when the date changes, deleted when the
switch goes off, never touches an event it did not make. Invented people; eri-pim is replaced by a stand."""
import conftest  # noqa: F401  (puts the service on sys.path)
import pytest
from fastapi import HTTPException

from brain_api import birthday_events as be


class Stand:
    """eri-pim: the birthday list of the opted-in contacts and one calendar."""

    def __init__(self):
        self.rows = []
        self.events = {}            # uid -> {uid, summary, start}
        self.writes = []
        self.no_calendar = False

    async def call(self, act, method, path, params=None, body=None):
        if path == "/v1/crm/birthdays-today":
            assert params["tag"] == "notifica-compleanno" and params["all"] == "1"
            return {"birthdays": self.rows}
        if self.no_calendar:
            raise HTTPException(404, "calendar 'x' not found", headers={"X-Error-Code": "calendar.not_found"})
        if method == "GET" and path == "/v1/calendar/events":
            assert params["calendar"] == be.calendar_name()
            return {"events": list(self.events.values())}
        if method == "POST" and path == "/v1/calendar/events":
            self.writes.append(("POST", body))
            if body["uid"] in self.events:
                raise HTTPException(409, "exists", headers={"X-Error-Code": "calendar.uid_exists"})
            assert body["all_day"] and body["transparent"] and body["rrule"] == "FREQ=YEARLY" and "alarm_minutes" not in body
            self.events[body["uid"]] = {"uid": body["uid"], "summary": body["summary"], "start": body["start"]}
            return self.events[body["uid"]]
        if method == "DELETE":
            uid = path.rsplit("/", 1)[1]
            self.writes.append(("DELETE", uid))
            self.events.pop(uid, None)
            return {"deleted": uid}
        raise AssertionError((method, path))


@pytest.fixture
def stand(monkeypatch):
    s = Stand()
    monkeypatch.setattr(be._pim, "call", s.call)
    monkeypatch.setenv("CRM_BACKEND", "pim")
    monkeypatch.setenv("CALENDAR_BACKEND", "pim")
    monkeypatch.setenv("BIRTHDAY_CALENDAR_EVENTS", "1")
    return s


def row(i, name, month, day, year=None):
    return {"id": i, "name": name, "month": month, "day": day, "year": year}


async def run(act="alice", only=None):
    return await be.reconcile(object(), act, only_id=only)


@pytest.mark.asyncio
async def test_one_event_per_opted_in_contact_and_a_second_run_writes_nothing(stand):
    stand.rows = [row(5, "Nova Lindqvist", 8, 21, 1991), row(6, "Luna Okoye", 7, 2)]
    first = await run()
    assert first["status"] == "ok" and first["created"] == 2
    ev = stand.events["eri-birthday-5"]
    assert ev["start"] == "1991-08-21"
    assert ev["summary"] == "Birthday: Nova Lindqvist"
    assert stand.events["eri-birthday-6"]["start"] == "2000-07-02"          # year unknown: a leap year, same every year
    before = len(stand.writes)
    again = await run()
    assert again["created"] == 0 and again["unchanged"] == 2 and len(stand.writes) == before


@pytest.mark.asyncio
async def test_a_changed_date_replaces_the_event_and_a_switch_off_deletes_it(stand):
    stand.rows = [row(5, "Nova Lindqvist", 8, 21, 1991)]
    await run()
    stand.rows = [row(5, "Nova Lindqvist", 8, 22, 1991)]
    r = await run()
    assert r["updated"] == 1 and stand.events["eri-birthday-5"]["start"] == "1991-08-22"
    stand.rows = []                                                          # the switch is off: the contact is no longer listed
    r = await run()
    assert r["deleted"] == 1 and stand.events == {}


@pytest.mark.asyncio
async def test_only_its_own_events_are_ever_touched(stand):
    stand.events = {"urn:uuid:keep-me-1234": {"uid": "urn:uuid:keep-me-1234", "summary": "Dentist", "start": "2027-01-05"}}
    stand.rows = []
    r = await run()
    assert r["deleted"] == 0 and "urn:uuid:keep-me-1234" in stand.events


@pytest.mark.asyncio
async def test_the_toggle_of_one_contact_leaves_the_others_alone(stand):
    stand.rows = [row(5, "Nova Lindqvist", 8, 21, 1991), row(6, "Luna Okoye", 7, 2)]
    stand.events = {"eri-birthday-7": {"uid": "eri-birthday-7", "summary": "Birthday: Old", "start": "2000-01-01"}}
    r = await run(only=5)
    assert r["created"] == 1 and "eri-birthday-6" not in stand.events and "eri-birthday-7" in stand.events


@pytest.mark.asyncio
async def test_off_by_default_writes_and_reads_nothing(stand, monkeypatch):
    monkeypatch.delenv("BIRTHDAY_CALENDAR_EVENTS")
    stand.rows = [row(5, "Nova Lindqvist", 8, 21, 1991)]
    r = await run()
    assert r["status"] == "disabled" and stand.writes == [] and stand.events == {}


@pytest.mark.asyncio
async def test_a_missing_calendar_is_a_status_not_an_error(stand):
    stand.rows = [row(5, "Nova Lindqvist", 8, 21, 1991)]
    stand.no_calendar = True
    r = await run()
    assert r["status"] == "error" and r["created"] == 0


@pytest.mark.asyncio
async def test_needs_the_native_backends(stand, monkeypatch):
    monkeypatch.setenv("CALENDAR_BACKEND", "external")
    assert (await run())["status"] == "needs_pim"


def test_a_row_without_a_date_is_skipped():
    assert be.wanted({"id": 1, "name": "X", "month": None, "day": None}) is None
    assert be.wanted({"id": 1, "name": "X", "month": 13, "day": 1}) is None


def test_the_toggle_route_follows_the_switch_with_the_event(client, stand, monkeypatch):
    """POST birthday-notify: the tag write goes to eri-pim, then the one contact's event is made (flag on)."""
    from conftest import T_ALICE, bearer
    from brain_api import crm

    async def call(act, method, path, params=None, body=None):
        if path.endswith("/birthday-notify"):
            return {"contact_id": 5, "tag": "notifica-compleanno", "enabled": body["enabled"]}
        return await stand.call(act, method, path, params=params, body=body)

    monkeypatch.setattr(crm._pim, "call", call)
    stand.rows = [row(5, "Nova Lindqvist", 8, 21, 1991)]
    r = client.post("/v1/crm/contacts/5/birthday-notify", json={"enabled": True, "user_id": "alice"}, headers=bearer(T_ALICE))
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is True and r.json()["calendar"]["created"] == 1
    r = client.post("/v1/crm/birthday-events/sync?user_id=alice", headers=bearer(T_ALICE))
    assert r.status_code == 200 and r.json()["unchanged"] == 1
