# SPDX-License-Identifier: MPL-2.0
"""POST /v1/mcp-tokens/: an absurd expiry and a name taken by a concurrent request are answers, not 500s."""
from conftest import FAKE_DB, CALLERS


def H():
    return CALLERS["oidc-bob"]


def test_absurd_expiry_is_refused_not_a_database_error(client):
    r = client.post("/v1/mcp-tokens/", headers=H(), json={"name": "forever-ish", "expires_days": 10**12})
    assert r.status_code == 422 and r.headers.get("X-Error-Code") == "token.expiry_too_long", r.text


def test_zero_still_means_never_expires(client):
    r = client.post("/v1/mcp-tokens/", headers=H(), json={"name": "no-expiry", "expires_days": 0})
    assert r.status_code == 200, r.text


def test_a_name_taken_between_check_and_insert_is_409(client):
    class UniqueViolation(Exception):
        pgcode = "23505"

    def handler(sql, params):
        if " ".join(sql.split()).startswith("INSERT INTO mcp_tokens"):
            raise UniqueViolation("duplicate key value violates unique constraint")
        return None

    FAKE_DB.handler = handler
    r = client.post("/v1/mcp-tokens/", headers=H(), json={"name": "raced"})
    assert r.status_code == 409, r.text
