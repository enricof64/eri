# SPDX-License-Identifier: MPL-2.0
"""Secure defaults of eri-brain-api (SPEC §788): no interactive docs, no user list for anonymous callers,
security headers on every response."""
from conftest import CALLERS


def test_docs_and_openapi_are_off_by_default(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        for who in ("no-token", "service-all"):
            assert client.get(path, headers=CALLERS[who]).status_code in (401, 404), (path, who)


def test_about_hides_registered_users_from_anonymous_callers(client):
    anon = client.get("/v1/about").json()
    assert anon["owner_users"] == []
    assert anon["name"]                       # the page itself stays public


def test_about_offers_the_corresponding_source(client):
    """Source link (a courtesy under MPL-2.0): network users are told where the source is, anonymous ones too."""
    anon = client.get("/v1/about").json()
    assert anon["license"] == "MPL-2.0"
    assert anon["source"].startswith("https://")


def test_about_lists_users_for_a_caller_with_a_credential(client):
    for who in ("service-all", "admin-token", "alice-token"):
        assert client.get("/v1/about", headers=CALLERS[who]).json()["owner_users"], who


def test_responses_carry_security_headers(client):
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    # not added: they would break artifacts in frames and the native players of signed URLs
    assert "x-frame-options" not in r.headers
    assert "cross-origin-resource-policy" not in r.headers


def test_the_anonymous_lan_actor_of_log_mode_does_not_count_as_a_credential(monkeypatch):
    from types import SimpleNamespace
    from brain_api import status
    monkeypatch.setattr(status, "current_actor", lambda: SimpleNamespace(via="lan"))
    assert status._caller_proved_identity() is False
    monkeypatch.setattr(status, "current_actor", lambda: SimpleNamespace(via="mcp-token"))
    assert status._caller_proved_identity() is True


def test_docs_flag_turns_the_docs_back_on(monkeypatch):
    import rest_auth
    monkeypatch.delenv("ERI_API_DOCS", raising=False)
    assert rest_auth.docs_kwargs()["docs_url"] is None
    monkeypatch.setenv("ERI_API_DOCS", "1")
    assert rest_auth.docs_kwargs() == {}


# ── SPEC §788: enforce by default, the service token registers itself ─────────
import hashlib

from conftest import FAKE_DB

SERVICE = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"   # a hex token, not sbmcp_…


def _inserts():
    return [e for e in FAKE_DB.executed if "INSERT INTO mcp_tokens" in " ".join(e[0].split())]


def _handler(hash_row=False, name_row=False):
    def h(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT 1 FROM mcp_tokens WHERE token_hash"):
            return [(1,)] if hash_row else []
        if s.startswith("SELECT 1 FROM mcp_tokens WHERE name"):
            return [(1,)] if name_row else []
        return None
    return h


def test_service_token_is_registered_when_missing():
    from brain_api import tokens
    FAKE_DB.handler = _handler()
    assert tokens.register_service_token(SERVICE, "enforce") == "registered"
    (sql, params), = _inserts()
    assert params[0] == "internal-services" and params[1] == hashlib.sha256(SERVICE.encode()).hexdigest()
    assert SERVICE not in str(params)                   # only the hash is stored
    assert "'all'" in sql and "NULL" in sql             # scope all, no expiry


def test_registration_is_idempotent():
    from brain_api import tokens
    FAKE_DB.handler = _handler(hash_row=True)
    assert tokens.register_service_token(SERVICE, "enforce") == "present"
    assert not _inserts()


def test_a_different_token_with_the_same_name_is_never_overwritten():
    from brain_api import tokens
    FAKE_DB.handler = _handler(name_row=True)
    assert tokens.register_service_token(SERVICE, "enforce") == "name-taken"
    assert not _inserts()
    assert not [e for e in FAKE_DB.executed if "UPDATE mcp_tokens SET token_hash" in e[0] or "DELETE" in e[0]]


def test_explicit_log_mode_and_empty_token_touch_nothing():
    from brain_api import tokens
    assert tokens.register_service_token(SERVICE, "log") == "skipped"
    assert tokens.register_service_token("", "enforce") == "skipped"
    assert not FAKE_DB.executed


def test_unset_mode_means_enforce(monkeypatch):
    from brain_api import tokens
    monkeypatch.delenv("REST_AUTH_MODE", raising=False)
    FAKE_DB.handler = _handler(hash_row=True)
    assert tokens.register_service_token(SERVICE) == "present"      # not "skipped": the default is enforce


def test_a_db_error_never_stops_the_api(monkeypatch):
    from brain_api import tokens
    monkeypatch.setattr(tokens, "get_pg_conn", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert tokens.register_service_token(SERVICE, "enforce") == "error"
