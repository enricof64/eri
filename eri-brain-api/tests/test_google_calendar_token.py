# SPDX-License-Identifier: MPL-2.0
"""The Google Calendar access token for the sync runner: read for a linked calendar, write only with every gate open.
Fake Google, invented people, no network."""
from conftest import T_SERVICE, bearer
from brain_api import google_api as gapi
from test_google_connect import FULL, FULL_SCOPES, ALL_SCOPES, allow_changes, connect, finish, link, world  # noqa: F401,F811
from test_google_gmail import _refresh_forms

SVC = bearer(T_SERVICE)


def _tok(client, aid, use=None, user="bob"):
    return client.post(f"/v1/internal/google/calendar/{user}/{aid}/token", headers=SVC, json={"use": use} if use else None)


def _allowed(client, world):  # noqa: F811
    acc, r = allow_changes(client, world)
    assert finish(client, r.json()["state"]).status_code == 200
    return acc


def test_a_linked_calendar_gets_a_read_token_narrowed_to_the_read_scope(client, world):  # noqa: F811
    aid = link(client, world).json()["id"]
    r = _tok(client, aid)
    assert r.status_code == 200 and r.json()["access_token"] and r.headers["Cache-Control"] == "no-store"
    assert _refresh_forms(world)[-1].get("scope") == "https://www.googleapis.com/auth/calendar.readonly"


def test_a_write_token_needs_the_persons_consent(client, world):  # noqa: F811
    aid = link(client, world).json()["id"]
    r = _tok(client, aid, "write")
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "google.write_not_granted"
    assert FULL not in " ".join(f.get("scope", "") for f in _refresh_forms(world))


def test_a_write_token_is_the_full_calendar_scope_once_allowed(client, world):  # noqa: F811
    aid = _allowed(client, world)
    r = _tok(client, aid, "write")
    assert r.status_code == 200, r.text
    assert _refresh_forms(world)[-1].get("scope") == FULL


def test_the_global_kill_switch_stops_the_write_token(client, world, monkeypatch):  # noqa: F811
    aid = _allowed(client, world)
    monkeypatch.setenv("GOOGLE_WRITE", "0")
    r = _tok(client, aid, "write")
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "google.write_not_released"
    assert _tok(client, aid, "read").status_code == 200, "reading is unchanged"


def test_an_unknown_use_a_stranger_and_a_person_are_refused(client, world):  # noqa: F811
    aid = link(client, world).json()["id"]
    assert _tok(client, aid, "delete").status_code == 422
    assert _tok(client, aid, user="alice").status_code == 403
    r = client.post(f"/v1/internal/google/calendar/bob/{aid}/token", headers={"Authorization": "Bearer nope"})
    assert r.status_code in (401, 403)
