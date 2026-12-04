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


# ── audit 2026-12-04, N5: token flood ───────────────────────────────────────

def test_flood_of_random_tokens_does_not_wipe_valid_grants(client, fake):
    from assist import auth
    fake.add_token("sbmcp_ok", "erin+family", ["erin", "family"], name="phone")
    assert client.get("/v1/me", headers=bearer("sbmcp_ok")).status_code == 200
    base = len([c for c in fake.calls if c.url.path == "/v1/mcp-tokens/verify"])
    for i in range(auth.NEG_CACHE_MAX + 50):                  # far more than the old 1000-entry wipe threshold
        auth._deny(f"h{i}", 0.0)
    assert client.get("/v1/me", headers=bearer("sbmcp_ok")).status_code == 200
    now = len([c for c in fake.calls if c.url.path == "/v1/mcp-tokens/verify"])
    assert now == base, "the valid grant must survive a flood of denials without a new verify"
    assert len(auth._neg_cache) <= auth.NEG_CACHE_MAX


def test_failed_tokens_are_throttled_per_peer_without_calling_mem0(client, fake, monkeypatch):
    from assist import auth
    monkeypatch.setattr(auth, "_fail_window", auth.FailureWindow(3))
    for i in range(3):
        assert client.get("/v1/me", headers=bearer(f"sbmcp_bad{i}")).status_code == 401
    calls = len([c for c in fake.calls if c.url.path == "/v1/mcp-tokens/verify"])
    r = client.get("/v1/me", headers=bearer("sbmcp_bad99"))
    assert r.status_code == 429 and r.json()["error"]["code"] == "auth.throttled"
    assert len([c for c in fake.calls if c.url.path == "/v1/mcp-tokens/verify"]) == calls


def test_valid_cached_token_still_works_while_the_peer_is_throttled(client, fake, monkeypatch):
    from assist import auth
    fake.add_token("sbmcp_ok", "erin+family", ["erin", "family"], name="phone")
    assert client.get("/v1/me", headers=bearer("sbmcp_ok")).status_code == 200
    monkeypatch.setattr(auth, "_fail_window", auth.FailureWindow(1))
    client.get("/v1/me", headers=bearer("sbmcp_bad"))
    assert client.get("/v1/me", headers=bearer("sbmcp_ok")).status_code == 200


def test_oversized_token_is_refused_before_any_lookup(client, fake):
    r = client.get("/v1/me", headers=bearer("sbmcp_" + "x" * 600))
    assert r.status_code == 401
    assert not any("verify" in p for p in fake.paths())


def test_throttle_uses_the_real_client_not_the_proxy(client, fake, monkeypatch):
    """Behind a trusted proxy the failures of one client must not lock the others out."""
    from assist import auth
    # the TestClient peer is not an IP: stand in for clientip.client_ip behind a trusted proxy
    monkeypatch.setattr("assist.clientip.client_ip", lambda r: r.headers.get("x-forwarded-for") or "?")
    monkeypatch.setattr(auth, "_fail_window", auth.FailureWindow(2))
    fake.add_token("sbmcp_new", "erin+family", ["erin", "family"], name="phone")
    bad = {"X-Forwarded-For": "203.0.113.9"}
    for i in range(2):
        client.get("/v1/me", headers={**bearer(f"sbmcp_bad{i}"), **bad})
    assert client.get("/v1/me", headers={**bearer("sbmcp_bad9"), **bad}).status_code == 429
    other = client.get("/v1/me", headers={**bearer("sbmcp_new"), "X-Forwarded-For": "203.0.113.77"})
    assert other.status_code == 200


def test_a_known_good_token_reverifies_while_its_peer_is_throttled(client, fake, monkeypatch):
    """The grant lives 60 s: after it expires the next request verifies again, and a spray from the same (shared)
    peer must not be able to turn that into a 429 for the legitimate user."""
    from assist import auth
    fake.add_token("sbmcp_ok", "erin+family", ["erin", "family"], name="phone")
    assert client.get("/v1/me", headers=bearer("sbmcp_ok")).status_code == 200
    monkeypatch.setattr(auth, "_fail_window", auth.FailureWindow(1))
    assert client.get("/v1/me", headers=bearer("sbmcp_bad")).status_code == 401
    assert client.get("/v1/me", headers=bearer("sbmcp_bad2")).status_code == 429       # the peer is tripped
    auth._cache.clear()                                                                # the grant expired
    assert client.get("/v1/me", headers=bearer("sbmcp_ok")).status_code == 200
