# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §94.4: device tokens for «Accedi con Pocket ID», minted for brain-assist
only, with the rules of «Collega l'app», for registered active people only."""
import json

import pytest

from conftest import CALLERS, FAKE_DB, srv


def _inserts():
    return [p for sql, p in FAKE_DB.executed if "INSERT INTO mcp_tokens" in sql]


def _audits():
    return [p for sql, p in FAKE_DB.executed if sql.startswith("INSERT INTO brain_admin_audit")]


BODY = {"user_id": "bob", "name": "app-bob-pixel9", "provider": "pocket-id", "label": "Pixel 9"}


def test_service_mints_an_at_me_token_owned_by_the_person(client):
    r = client.post("/v1/app-login/mint", headers=CALLERS["service-all"], json=BODY)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["token"].startswith("sbmcp_") and d["name"] == "app-bob-pixel9"
    assert d["user_scope"] == "bob+family"
    assert r.headers["cache-control"] == "no-store"
    (p,) = _inserts()
    assert p[0] == "app-bob-pixel9" and p[3] == "bob+family" and p[4] == "bob" and p[5] == "365"
    (a,) = _audits()
    assert a[0] == "login:pocket-id" and a[2] == "bob" and a[3] == "token.login_mint"
    assert d["token"] not in json.dumps(a)


@pytest.mark.parametrize("caller", ["bob-token", "alice-token", "personal-all", "admin-token",
                                    "oidc-alice", "no-token"])
def test_only_the_service_may_mint(client, caller):
    r = client.post("/v1/app-login/mint", headers=CALLERS[caller], json=BODY)
    assert r.status_code in (401, 403)
    assert _inserts() == []


@pytest.mark.parametrize("uid", ["helper", "family", "stranger"])
def test_agents_shared_accounts_and_strangers_get_nothing(client, uid):
    r = client.post("/v1/app-login/mint", headers=CALLERS["service-all"],
                    json={**BODY, "user_id": uid, "name": f"app-{uid}-pixel9"})
    assert r.status_code == 403 and r.headers.get("X-Error-Code") == "login.user_unknown"
    assert _inserts() == []


def test_deactivated_person_gets_nothing(client):
    srv._REG_CACHE["users"]["bob"] = {**srv._REG_CACHE["users"]["bob"], "active": False}  # a copy: REGISTRY is shared
    r = client.post("/v1/app-login/mint", headers=CALLERS["service-all"], json=BODY)
    assert r.status_code == 403 and _inserts() == []


@pytest.mark.parametrize("name", ["app-alice-pixel9", "bob-pixel9", "app-bob-", "app-bob-UPPER"])
def test_the_name_must_be_the_persons_device(client, name):
    r = client.post("/v1/app-login/mint", headers=CALLERS["service-all"], json={**BODY, "name": name})
    assert r.status_code == 422 and _inserts() == []


def test_a_taken_name_gets_a_suffix(client):
    taken = {"app-bob-pixel9", "app-bob-pixel9-2"}

    def handler(sql, params):
        if sql.strip().startswith("SELECT 1 FROM mcp_tokens WHERE name=%s"):
            return [(1,)] if params[0] in taken else []
        return None

    FAKE_DB.handler = handler
    r = client.post("/v1/app-login/mint", headers=CALLERS["service-all"], json=BODY)
    assert r.status_code == 200 and r.json()["name"] == "app-bob-pixel9-3", r.text


def test_revoke_by_hash_service_only(client):
    h = "a" * 64
    FAKE_DB.handler = lambda sql, params: ([("app-bob-pixel9", "bob")]
                                           if sql.startswith("DELETE FROM mcp_tokens WHERE token_hash") else None)
    assert client.post("/v1/app-login/revoke", headers=CALLERS["bob-token"],
                       json={"token_hash": h}).status_code == 403
    r = client.post("/v1/app-login/revoke", headers=CALLERS["service-all"], json={"token_hash": h})
    assert r.status_code == 200 and r.json() == {"revoked": "app-bob-pixel9"}
    assert client.post("/v1/app-login/revoke", headers=CALLERS["service-all"],
                       json={"token_hash": "nope"}).status_code == 422


def test_revoke_unknown_is_404(client):
    r = client.post("/v1/app-login/revoke", headers=CALLERS["service-all"], json={"token_hash": "b" * 64})
    assert r.status_code == 404
