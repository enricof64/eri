# SPDX-License-Identifier: MPL-2.0
"""`POST /v1/people/signals` (roadmap C3): a read-only composition of eri-pim routes. Invented people; eri-pim is replaced by a stand."""
import logging
from datetime import date

import conftest  # noqa: F401  (puts the service on sys.path)
import pytest
from conftest import T_ALICE, T_BOB, bearer
from fastapi import HTTPException

from brain_api import people_signals as ps

TODAY = "2026-12-23"
SECRET_TEXT = "send Dora the lemon-tree cuttings"


class Stand:
    def __init__(self):
        self.calls = []
        self.heat_off = False
        self.missing = set()
        self.no_switch = set()

    async def call(self, act, method, path, params=None, body=None):
        self.calls.append((method, path, dict(params or {})))
        if path == "/v1/pim/commitments":
            return {"commitments": [
                {"id": 11, "person_id": 5, "text": SECRET_TEXT, "due": "2026-12-24", "status": "open", "direction": "owed_by_me"},
                {"id": 12, "person_id": 99, "text": "not asked", "due": None}]}
        pid = int(path.split("/")[-2] if path.endswith("/heatmap") else path.split("/")[-1])
        if pid in self.missing:
            raise HTTPException(404, "not found")
        if path.endswith("/heatmap"):
            if self.heat_off:
                raise HTTPException(404, "pim.interactions_disabled")
            return {"summary": {"days_since": 80 if pid == 5 else None}}
        tags = ["notifica-compleanno"] if pid not in self.no_switch else []
        return {"contact": {"complete_name": f"Person {pid}", "information": {"dates": {"birthdate": {"date": "1980-12-26T00:00:00Z"}}}}, "tags": tags}


@pytest.fixture
def stand(monkeypatch):
    s = Stand()
    monkeypatch.setattr(ps._pim, "call", s.call)
    monkeypatch.setenv("CRM_BACKEND", "pim")
    return s


def test_birthday_distance_handles_year_end_and_leap_day():
    assert ps.days_to_birthday("1980-12-26", date(2026, 12, 23)) == 3
    assert ps.days_to_birthday("1980-12-23", date(2026, 12, 23)) == 0
    assert ps.days_to_birthday("1980-01-02", date(2026, 12, 23)) == 10        # next year
    assert ps.days_to_birthday("2000-02-29", date(2027, 2, 27)) == 2          # 1 March in a year without one
    assert ps.days_to_birthday("nonsense", date(2026, 12, 23)) is None


def test_signals_for_the_named_people_only(client, stand):
    r = client.post("/v1/people/signals", json={"user_id": "alice", "people": [5, 6], "today": TODAY}, headers=bearer(T_ALICE))
    assert r.status_code == 200, r.text
    got = {p["id"]: p for p in r.json()["people"]}
    assert got[5]["days_since"] == 80 and got[5]["birthday_in"] == 3 and got[5]["name"] == "Person 5"
    assert got[5]["commitments"] == [{"id": 11, "text": SECRET_TEXT, "due": "2026-12-24"}]
    assert got[6]["commitments"] == [] and got[6]["days_since"] is None
    assert 99 not in got
    assert all(m == "GET" for m, _, _ in stand.calls)                        # it reads, it never writes
    assert ("GET", "/v1/pim/commitments", {"user_id": "alice", "status": "open", "direction": "owed_by_me"}) in stand.calls


def test_switch_off_is_no_heatmap_not_an_error(client, stand):
    stand.heat_off = True
    r = client.post("/v1/people/signals", json={"user_id": "alice", "people": [5], "today": TODAY}, headers=bearer(T_ALICE))
    assert r.status_code == 200 and r.json()["people"][0]["days_since"] is None and r.json()["people"][0]["birthday_in"] == 3


def test_no_birthday_switch_no_birthday_signal(client, stand):
    """A card without the birthday switch gets no birthday heads-up, whatever its date."""
    stand.no_switch = {6}
    r = client.post("/v1/people/signals", json={"user_id": "alice", "people": [5, 6], "today": TODAY}, headers=bearer(T_ALICE))
    got = {p["id"]: p for p in r.json()["people"]}
    assert got[5]["birthday_in"] == 3 and got[6]["birthday_in"] is None


def test_a_person_that_is_not_there_is_left_out(client, stand):
    stand.missing = {6}
    r = client.post("/v1/people/signals", json={"user_id": "alice", "people": [5, 6], "today": TODAY}, headers=bearer(T_ALICE))
    assert [p["id"] for p in r.json()["people"]] == [5]


def test_needs_the_pim_backend(client, stand, monkeypatch):
    monkeypatch.setenv("CRM_BACKEND", "external")
    r = client.post("/v1/people/signals", json={"user_id": "alice", "people": [5]}, headers=bearer(T_ALICE))
    assert r.status_code == 503 and r.headers["X-Error-Code"] == "people.pim_required"


def test_another_persons_data_is_refused(client, stand):
    r = client.post("/v1/people/signals", json={"user_id": "alice", "people": [5]}, headers=bearer(T_BOB))
    assert r.status_code == 403 and stand.calls == []
    assert client.post("/v1/people/signals", json={"people": [5]}).status_code in (401, 403)


def test_a_commitment_text_is_never_logged(client, stand, caplog):
    caplog.set_level(logging.DEBUG)
    r = client.post("/v1/people/signals", json={"user_id": "alice", "people": [5], "today": TODAY}, headers=bearer(T_ALICE))
    assert r.status_code == 200
    assert SECRET_TEXT not in caplog.text and "Person 5" not in caplog.text


def test_too_many_people_and_a_bad_date(client, stand):
    assert client.post("/v1/people/signals", json={"user_id": "alice", "people": list(range(101))}, headers=bearer(T_ALICE)).status_code == 422
    assert client.post("/v1/people/signals", json={"user_id": "alice", "people": [5], "today": "x"}, headers=bearer(T_ALICE)).status_code == 422
