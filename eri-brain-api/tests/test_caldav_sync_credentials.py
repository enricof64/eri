# SPDX-License-Identifier: MPL-2.0
"""The CalDAV credentials for the sync runner: service-only, own calendar only, no-store, never in a log. Invented host and password."""
import logging

from conftest import T_SERVICE, bearer
from brain_api import calendar as cal

SVC = bearer(T_SERVICE)
PW = "invented-pw-4f9c"  # gitleaks:allow


def _post(client, user="bob", account="caldav", headers=SVC):
    return client.post(f"/v1/internal/caldav/{user}/{account}/credentials", headers=headers)


def _linked(monkeypatch, creds=("https://dav.example.test/dav", "bob", PW), borrowed=False):
    monkeypatch.setattr(cal, "_caldav_creds_for", lambda u: creds)
    monkeypatch.setattr(cal, "_caldav_shared_borrowed", lambda u: borrowed)


def test_the_service_gets_the_connector_credentials_without_caching(client, monkeypatch):
    _linked(monkeypatch)
    r = _post(client)
    assert r.status_code == 200, r.text
    assert r.json() == {"url": "https://dav.example.test/dav", "user": "bob", "password": PW}
    assert r.headers["Cache-Control"] == "no-store"


def test_nobody_but_a_service_can_ask(client, monkeypatch):
    _linked(monkeypatch)
    assert _post(client, headers={"Authorization": "Bearer nope"}).status_code in (401, 403)
    assert _post(client, headers={}).status_code in (401, 403)


def test_a_person_without_a_calendar_a_stranger_and_another_connector_are_refused(client, monkeypatch):
    _linked(monkeypatch, creds=("", "", ""))
    r = _post(client)
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "caldav.not_enabled"
    _linked(monkeypatch)
    assert _post(client, user="nobody").status_code == 403
    r = _post(client, account="nextcloud")
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "caldav.bad_account"


def test_a_scope_that_borrows_another_calendar_gets_no_credentials_to_write_with(client, monkeypatch):
    _linked(monkeypatch, borrowed=True)
    r = _post(client, user="family")
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "caldav.borrowed_calendar"
    assert PW not in r.text


def test_the_password_is_in_no_log_and_no_error(client, monkeypatch, caplog):
    _linked(monkeypatch)
    with caplog.at_level(logging.DEBUG):
        _post(client)
        _post(client, account="nextcloud")
        _post(client, user="nobody")
    assert PW not in caplog.text
