# SPDX-License-Identifier: AGPL-3.0-only
"""First-run welcome (#381): /v1/me/welcome, per person, stored in brain_settings."""
import json

import pytest

from conftest import CALLERS, FAKE_DB


@pytest.fixture
def store():
    rows = {}

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT value FROM brain_settings WHERE key=%s"):
            return [(rows[params[0]],)] if params[0] in rows else []
        if s.startswith("INSERT INTO brain_settings") and params and params[0].startswith("welcome:"):
            rows[params[0]] = json.loads(params[1])
            return []
        if s.startswith("DELETE FROM brain_settings WHERE key=%s"):
            rows.pop(params[0], None)
            return []
        return None

    FAKE_DB.handler = handler
    yield rows
    FAKE_DB.handler = None


def test_fresh_person_is_not_dismissed(client, store):
    r = client.get("/v1/me/welcome", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200
    assert r.json() == {"dismissed": False, "dismissed_at": None}


def test_put_true_dismisses_and_stores_per_person_key(client, store):
    r = client.put("/v1/me/welcome", json={"dismissed": True}, headers=CALLERS["oidc-bob"])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["dismissed"] is True and d["dismissed_at"]
    assert set(store) == {"welcome:bob"}
    assert store["welcome:bob"]["dismissed_at"] == d["dismissed_at"]
    g = client.get("/v1/me/welcome", headers=CALLERS["oidc-bob"]).json()
    assert g["dismissed"] is True and g["dismissed_at"] == d["dismissed_at"]


def test_dismissal_is_per_person(client, store):
    client.put("/v1/me/welcome", json={"dismissed": True}, headers=CALLERS["oidc-bob"])
    r = client.get("/v1/me/welcome", headers=CALLERS["oidc-alice"])
    assert r.json() == {"dismissed": False, "dismissed_at": None}
    assert "welcome:alice" not in store


def test_second_dismiss_keeps_first_timestamp(client, store):
    store["welcome:bob"] = {"dismissed_at": "2026-01-01T00:00:00+00:00"}
    r = client.put("/v1/me/welcome", json={"dismissed": True}, headers=CALLERS["oidc-bob"])
    assert r.json() == {"dismissed": True, "dismissed_at": "2026-01-01T00:00:00+00:00"}
    assert store["welcome:bob"] == {"dismissed_at": "2026-01-01T00:00:00+00:00"}


def test_put_false_undismisses_and_deletes_row(client, store):
    client.put("/v1/me/welcome", json={"dismissed": True}, headers=CALLERS["oidc-bob"])
    r = client.put("/v1/me/welcome", json={"dismissed": False}, headers=CALLERS["oidc-bob"])
    assert r.status_code == 200
    assert r.json() == {"dismissed": False, "dismissed_at": None}
    assert "welcome:bob" not in store
    g = client.get("/v1/me/welcome", headers=CALLERS["oidc-bob"]).json()
    assert g == {"dismissed": False, "dismissed_at": None}


def test_needs_credentials(client, store):
    assert client.get("/v1/me/welcome", headers=CALLERS["no-token"]).status_code in (401, 403)
    assert client.put("/v1/me/welcome", json={"dismissed": True},
                      headers=CALLERS["no-token"]).status_code in (401, 403)
    assert store == {}


def test_db_error_on_read_answers_not_dismissed(client, store):
    def boom(sql, params):
        if " ".join(sql.split()).startswith("SELECT value FROM brain_settings"):
            raise RuntimeError("db down")
        return None

    FAKE_DB.handler = boom
    r = client.get("/v1/me/welcome", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200
    assert r.json() == {"dismissed": False, "dismissed_at": None}


def test_bad_body_is_422(client, store):
    r = client.put("/v1/me/welcome", json={"dismissed": "maybe"}, headers=CALLERS["oidc-bob"])
    assert r.status_code == 422
    assert store == {}
