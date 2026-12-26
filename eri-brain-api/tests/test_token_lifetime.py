# SPDX-License-Identifier: MPL-2.0
"""The token lifetime model (docs/dev/mcp-token-model.md): idle timeout, first-use notification, re-authentication to widen."""
import time

import pytest

from brain_api import tokens as T
from conftest import CALLERS, FAKE_DB

ADMIN = CALLERS["oidc-alice"]          # alice is the administrator of the test registry


def _idle_updates():
    return [p for s, p in FAKE_DB.executed if " ".join(s.split()).startswith("UPDATE mcp_tokens SET idle_days")]


def test_a_new_token_gets_the_default_idle_timeout(client):
    r = client.post("/v1/mcp-tokens/", headers=CALLERS["oidc-bob"], json={"name": "idle-default"})
    assert r.status_code == 200, r.text
    assert r.json()["idle_days"] == 90 and _idle_updates()[-1][0] == 90


def test_the_idle_timeout_is_chosen_or_switched_off(client, monkeypatch):
    r = client.post("/v1/mcp-tokens/", headers=CALLERS["oidc-bob"], json={"name": "idle-30", "idle_days": 30})
    assert r.json()["idle_days"] == 30
    n = len(_idle_updates())
    r = client.post("/v1/mcp-tokens/", headers=CALLERS["oidc-bob"], json={"name": "idle-none", "idle_days": 0})
    assert r.status_code == 200 and r.json()["idle_days"] is None and len(_idle_updates()) == n
    monkeypatch.setenv("ERI_TOKEN_IDLE_DAYS", "0")
    r = client.post("/v1/mcp-tokens/", headers=CALLERS["oidc-bob"], json={"name": "idle-env-off"})
    assert r.json()["idle_days"] is None and len(_idle_updates()) == n
    r = client.post("/v1/mcp-tokens/", headers=CALLERS["oidc-bob"], json={"name": "idle-bad", "idle_days": -1})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "token.idle_invalid"


def test_the_default_lifetime_is_90_days_and_configurable(monkeypatch):
    assert T.default_expiry_days() == 90 and T.default_idle_days() == 90
    monkeypatch.setenv("ERI_TOKEN_DEFAULT_DAYS", "30")
    monkeypatch.setenv("ERI_TOKEN_IDLE_DAYS", "junk")
    assert T.default_expiry_days() == 30 and T.default_idle_days() == 90
    assert T.TokenCreateRequest(name="x").expires_days == 30


class _Act:
    def __init__(self, via):
        self.via = via


NOW = 1_800_000_000.0


@pytest.mark.parametrize("via,scope,hdr,want", [
    ("oidc", "bob+family", None, None),                         # not a widening
    ("oidc", "all", None, "no_auth_time"),
    ("oidc", "all", str(NOW - 10), None),
    ("oidc", "all", str(NOW - 4000), "stale"),
    ("oidc", "all", str(NOW + 3600), "stale"),                  # from the future: not believed
    ("oidc", "all", "junk", "no_auth_time"),
    ("mcp-token", "all", str(NOW), "person_only"),              # a token can never re-authenticate
    ("lan", "all", str(NOW), "person_only"),
    ("service-token", "all", str(NOW), "person_only"),
    ("admin-token", "all", None, None),                          # break-glass: the admin secret is the proof
])
def test_widening_needs_a_fresh_person_only_authentication(via, scope, hdr, want, monkeypatch):
    monkeypatch.setenv("ERI_TRUST_AUTH_TIME_HEADER", "1")      # the operator's edge sets it from the verified token
    h = {T.H_AUTH_TIME: hdr} if hdr else {}
    assert T.widening_reauth_problem(_Act(via), h, scope, now=NOW) == want


def test_an_all_token_is_logged_by_default_and_refused_when_enforced(client, monkeypatch):
    r = client.post("/v1/mcp-tokens/", headers=ADMIN, json={"name": "all-log", "user_scope": "all"})
    assert r.status_code == 200, r.text                          # `log`: nobody is locked out by the upgrade
    monkeypatch.setenv("ERI_TOKEN_REAUTH", "enforce")
    r = client.post("/v1/mcp-tokens/", headers=ADMIN, json={"name": "all-enf", "user_scope": "all"})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "token.reauth_required", r.text
    fresh = {**ADMIN, T.H_AUTH_TIME: str(int(time.time()))}
    r = client.post("/v1/mcp-tokens/", headers=fresh, json={"name": "all-ignored", "user_scope": "all"})
    assert r.status_code == 403, r.text                          # a client-sent time is not believed by default
    monkeypatch.setenv("ERI_TRUST_AUTH_TIME_HEADER", "1")
    r = client.post("/v1/mcp-tokens/", headers=fresh, json={"name": "all-fresh", "user_scope": "all"})
    assert r.status_code == 200, r.text
    r = client.post("/v1/mcp-tokens/", headers=CALLERS["admin-token"], json={"name": "all-glass", "user_scope": "all"})
    assert r.status_code == 200, r.text                          # break-glass
    r = client.post("/v1/mcp-tokens/", headers=CALLERS["oidc-bob"], json={"name": "bob-plain"})
    assert r.status_code == 200, r.text                          # a personal token never asks


def test_the_first_use_is_announced_once_to_the_owner(client, monkeypatch):
    sent = []
    monkeypatch.setattr(T, "_notify_first_use", lambda name, owner: sent.append((name, owner)))
    h = "a" * 64
    rows = {"first": True}

    def handler(sql, params):
        if "UPDATE mcp_tokens SET last_used_at" in " ".join(sql.split()):
            return [("agent-x", "bob", None, "bob", None, None, rows["first"])]
        return None

    FAKE_DB.handler = handler
    assert client.post("/v1/mcp-tokens/verify", json={"token_hash": h}).json()["valid"] is True
    rows["first"] = False
    T._verify_neg.clear()
    client.post("/v1/mcp-tokens/verify", json={"token_hash": h})
    assert sent == [("agent-x", "bob")]


@pytest.mark.parametrize("mode,name,owner,sends", [
    ("all", "claude-code", "bob", True), ("all", "app-bob-phone", "bob", True), ("agents", "app-bob-phone", "bob", False),
    ("agents", "claude-code", "bob", True), ("off", "claude-code", "bob", False),
    ("all", "internal-services", "bob", False), ("all", "claude-code", "system", False), ("all", "claude-code", "", False),
])
def test_who_gets_the_first_use_push(monkeypatch, mode, name, owner, sends):
    started = []

    class Th:
        def __init__(self, target, **kw):
            started.append(target)

        def start(self):
            pass

    monkeypatch.setenv("ERI_TOKEN_FIRST_USE_NOTIFY", mode)
    monkeypatch.setattr("threading.Thread", Th)
    T._notify_first_use(name, owner)
    assert bool(started) is sends


def test_the_listing_shows_the_idle_timeout_and_first_use(client):
    import datetime as dt
    now = dt.datetime(2026, 12, 24, tzinfo=dt.timezone.utc)

    def handler(sql, params):
        if " ".join(sql.split()).startswith("SELECT id, name, token_prefix") and "idle_days" in sql:
            return [(1, "t", "sbmcp_x", now, now, "bob", None, "bob", None, None, None, 90, now)]
        return None

    FAKE_DB.handler = handler
    t = client.get("/v1/mcp-tokens/", headers=ADMIN).json()["tokens"][0]
    assert t["idle_days"] == 90 and t["first_used_at"].startswith("2026-12-24")


# ── TOKEN_POLICY_STRICT (default off) ───────────────────────────────────────────────────────────────

def test_strict_refuses_never_expires_and_no_idle_for_a_non_admin(client, monkeypatch):
    monkeypatch.setenv("TOKEN_POLICY_STRICT", "1")
    r = client.post("/v1/mcp-tokens/", headers=CALLERS["oidc-bob"], json={"name": "forever", "expires_days": 0})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "token.never_expires_admin_only"
    r = client.post("/v1/mcp-tokens/", headers=CALLERS["oidc-bob"], json={"name": "no-idle", "idle_days": 0})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "token.no_idle_admin_only"
    assert client.post("/v1/mcp-tokens/", headers=CALLERS["oidc-bob"], json={"name": "ok-one", "expires_days": 30}).status_code == 200
    # an administrator keeps the choice
    assert client.post("/v1/mcp-tokens/", headers=ADMIN, json={"name": "admin-forever", "expires_days": 0}).status_code == 200


def test_policy_off_keeps_the_old_behaviour(client, monkeypatch):
    monkeypatch.delenv("TOKEN_POLICY_STRICT", raising=False)
    r = client.post("/v1/mcp-tokens/", headers=CALLERS["oidc-bob"], json={"name": "forever-ok", "expires_days": 0})
    assert r.status_code == 200


def test_policy_report_is_admin_only_and_carries_no_secret(client):
    assert client.get("/v1/mcp-tokens/policy-report", headers=CALLERS["oidc-bob"]).status_code == 403
    FAKE_DB.handler = lambda sql, params: (
        [("old-agent", "all", "", None, None, None, None)]
        if sql.strip().upper().startswith("SELECT NAME, USER_SCOPE") else None)
    r = client.get("/v1/mcp-tokens/policy-report", headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["strict"] is False and "old-agent" in [t["name"] for t in body["tokens"]]
    assert "token_hash" not in r.text and "token_prefix" not in r.text


def test_the_auth_time_header_is_ignored_unless_the_edge_is_trusted(monkeypatch):
    from brain_api.second_factor import auth_time_from_headers
    h = {T.H_AUTH_TIME: str(NOW)}
    monkeypatch.delenv("ERI_TRUST_AUTH_TIME_HEADER", raising=False)
    assert auth_time_from_headers(h) is None
    assert T.widening_reauth_problem(_Act("oidc"), h, "all", now=NOW) == "no_auth_time"
    monkeypatch.setenv("ERI_TRUST_AUTH_TIME_HEADER", "1")
    assert auth_time_from_headers(h) == NOW and auth_time_from_headers({T.H_AUTH_TIME: "junk"}) is None
