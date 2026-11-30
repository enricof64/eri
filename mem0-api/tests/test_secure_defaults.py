"""Secure defaults of mem0-api (SPEC §788): no interactive docs, no user list for anonymous callers,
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
    from mem0api import status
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
