# SPDX-License-Identifier: AGPL-3.0-only
from conftest import bearer


def test_health_is_public(client):
    assert client.get("/health").json()["status"] == "ok"


def test_missing_token_401(client):
    r = client.get("/v1/me")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth.missing"


def test_non_sbmcp_token_rejected_without_calling_mem0(client, fake):
    r = client.get("/v1/me", headers=bearer("plain-service-token"))
    assert r.status_code == 401
    assert not any("verify" in p for p in fake.paths())


def test_invalid_token_401(client, fake):
    r = client.get("/v1/me", headers=bearer("sbmcp_nope"))
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth.invalid"


def test_valid_token_profile_and_cache(client, fake):
    fake.add_token("sbmcp_ok", "erin+family", ["erin", "family", "assistant"], name="phone")
    r1 = client.get("/v1/me", headers=bearer("sbmcp_ok"))
    r2 = client.get("/v1/me", headers=bearer("sbmcp_ok"))
    assert r1.status_code == 200 and r2.status_code == 200
    d = r1.json()
    assert d["user_id"] == "erin" and d["display_name"] == "Erin"
    assert d["scope"] == ["erin", "family", "assistant"]
    # Il token NON esce mai dal processo in chiaro: solo l'hash.
    verifies = [c for c in fake.calls if c.url.path == "/v1/mcp-tokens/verify"]
    assert len(verifies) == 1, "il verdetto deve restare in cache"
    assert b"sbmcp_ok" not in verifies[0].content


def test_primary_is_first_of_declared_scope(client, fake):
    fake.add_token("sbmcp_cleo", "cleo+family", ["cleo", "family"])
    assert client.get("/v1/me", headers=bearer("sbmcp_cleo")).json()["user_id"] == "cleo"


def test_verify_down_fails_closed(client, fake):
    fake.verify_down = True
    r = client.get("/v1/me", headers=bearer("sbmcp_ok"))
    assert r.status_code == 503


def test_narrowed_token_is_refused(client, fake):
    """SPEC §65: a token bound to a project / capabilities never reaches brain-assist."""
    import hashlib
    for extra in ({"project_id": "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"}, {"capabilities": ["tickets.read"]}):
        tok = "sbmcp_narrowed_" + ("p" if "project_id" in extra else "c")
        h = hashlib.sha256(tok.encode()).hexdigest()
        fake.tokens[h] = {"valid": True, "name": "agent", "user_scope": "w-7k2m9q4z+w-7k2m9q4z-agents",
                          "allowed_scopes": ["w-7k2m9q4z"], "space_id": "ws_01JABCDEFGHJKMNPQRSTVWXYZ0",
                          "created_by": "erin", **extra}
        r = client.get("/v1/me", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 403 and r.json()["error"]["code"] == "auth.narrowed_token"



def test_token_of_a_deactivated_person_is_denied_not_reread_from_user_scope(client, fake):
    """H1 (audit 2026-12): a verdict with no allowed_scopes (person deactivated after the token was issued) used to
    fall back to the declared scope "erin+family" and keep working."""
    fake.add_token("sbmcp_gone", "erin+family", [])
    r = client.get("/v1/me", headers=bearer("sbmcp_gone"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "auth.no_scope"
