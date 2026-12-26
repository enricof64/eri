# SPDX-License-Identifier: MPL-2.0
"""The CalDAV calendars a person can link for two-way sync: own calendar only, origin and path as a link stores them. Invented host."""
from conftest import CALLERS
from brain_api import calendar as cal

HOME = "/dav/calendars/bob/"


class C:
    def __init__(self, name, path, host="https://dav.example.test"):
        self.name, self.url = name, f"{host}{path}"


def _linked(monkeypatch, cals=None, creds=("https://dav.example.test/dav", "bob", "pw-x"), borrowed=False, access=None):
    monkeypatch.setenv("PIM_API", "on")
    monkeypatch.setattr(cal, "_caldav_creds_for", lambda u: creds)
    monkeypatch.setattr(cal, "_caldav_shared_borrowed", lambda u: borrowed)
    monkeypatch.setattr(cal, "_caldav_calendars", lambda c, only=None: cals if cals is not None else [C("Work", HOME + "work/"), C("Shared", HOME + "shared%20ro/")])
    monkeypatch.setattr(cal, "_caldav_access", lambda c, only=None: access if access is not None else {HOME + "work": (True, ""), HOME + "shared ro": (False, "read_only")})


def test_the_list_carries_the_origin_the_paths_and_who_may_write(client, monkeypatch):
    _linked(monkeypatch)
    r = client.get("/v1/pim-sync/caldav/calendars", headers=CALLERS["bob-token"])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["base_url"] == "https://dav.example.test"
    by = {c["name"]: c for c in d["calendars"]}
    assert by["Work"] == {"name": "Work", "remote_ref": HOME + "work/", "writable": True, "read_only_reason": ""}
    assert by["Shared"]["remote_ref"] == HOME + "shared%20ro/" and by["Shared"]["writable"] is False
    assert "pw-x" not in r.text


def test_flag_off_a_borrowed_calendar_and_no_connector_give_nothing(client, monkeypatch):
    _linked(monkeypatch)
    monkeypatch.delenv("PIM_API")
    r = client.get("/v1/pim-sync/caldav/calendars", headers=CALLERS["bob-token"])
    assert r.status_code == 404 and r.json()["detail"] == "pim.api_off"
    _linked(monkeypatch, borrowed=True)
    assert client.get("/v1/pim-sync/caldav/calendars", headers=CALLERS["bob-token"]).json() == {"base_url": "", "calendars": []}
    _linked(monkeypatch, creds=("", "", ""))
    assert client.get("/v1/pim-sync/caldav/calendars", headers=CALLERS["bob-token"]).json() == {"base_url": "", "calendars": []}


def test_a_person_cannot_list_somebody_elses_and_a_dead_server_is_a_plain_502(client, monkeypatch):
    _linked(monkeypatch)
    r = client.get("/v1/pim-sync/caldav/calendars?user_id=alice", headers=CALLERS["bob-token"])
    assert r.status_code == 403

    def boom(c, only=None):
        raise OSError("dav.example.test refused pw-x")
    monkeypatch.setattr(cal, "_caldav_calendars", boom)
    r = client.get("/v1/pim-sync/caldav/calendars", headers=CALLERS["bob-token"])
    assert r.status_code == 502 and "pw-x" not in r.text and "dav.example.test" not in r.text
