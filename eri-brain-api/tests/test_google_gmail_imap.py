# SPDX-License-Identifier: MPL-2.0
"""«Read my Gmail over IMAP» (owner decision 2026-12-23): the ONE place the full-mailbox scope may be requested.

Pins: it is asked only through the separate `gmail_imap` feature (never bundled, never on a plain reconnect, never on a new
account, never without the acknowledgement or the operator release), the token route needs all three gates, the token is
asked with exactly that scope and never falls back to an unscoped one, and «Stop» switches it off. Fake Google, no network."""
from urllib.parse import parse_qs

import httpx
import pytest

from conftest import CALLERS
from brain_api import google_api as gapi
from test_google_connect import CAL, RT_BOB, connect, finish, link, world  # noqa: F401  (world is a fixture)
from test_google_gmail import BOTH, GMAIL, SVC, add_mail, scopes_of

FULL = "https://mail.google.com/"
WITH_FULL = f"{BOTH} {FULL}"
OWN = CALLERS["oidc-bob"]


@pytest.fixture
def released(monkeypatch):
    monkeypatch.setenv("GMAIL_IMAP_FEATURES", "gmail_imap")


def mailbox(client, world):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)
    return done.json()["id"]


def ask_imap(client, aid, **kw):
    body = {"account_id": aid, "features": ["gmail_imap"], "acknowledge": True}
    body.update(kw)
    return connect(client, body=body)


def enable_imap(client, world, aid, scope=WITH_FULL):  # noqa: F811
    r = ask_imap(client, aid)
    assert r.status_code == 200, r.text
    world.plan.update(scope=scope, refresh="")
    return r, finish(client, r.json()["state"])


def _refresh_forms(g):
    return [{k: v[0] for k, v in parse_qs(r.content.decode()).items()} for r in g.requests
            if str(r.url).startswith(gapi.TOKEN_URL) and b"grant_type=refresh_token" in r.content]


# ── the scope lives in exactly one feature ───────────────────────────────────

def test_full_scope_is_in_exactly_one_feature_and_in_no_bundle():
    rows = [f for f, v in gapi.FEATURES.items() if gapi.GMAIL_FULL in v]
    assert rows == ["gmail_imap"] and gapi.FEATURES["gmail_imap"] == (FULL,)
    assert "gmail_imap" not in gapi.GMAIL_MAIL_FEATURES
    assert FULL not in gapi.scopes_for(list(gapi.GMAIL_MAIL_FEATURES))
    assert FULL not in gapi.scopes_for(["calendar_mirror", "calendar_twoway", "gmail_readonly", "drive_readonly"])


def test_operator_flag_defaults_off(monkeypatch):
    monkeypatch.delenv("GMAIL_IMAP_FEATURES", raising=False)
    assert gapi.imap_enabled() is False
    monkeypatch.setenv("GMAIL_IMAP_FEATURES", "gmail_modify")
    assert gapi.imap_enabled() is False
    monkeypatch.setenv("GMAIL_IMAP_FEATURES", " gmail_imap ")
    assert gapi.imap_enabled() is True


def test_setup_lists_the_full_scope_only_when_released(monkeypatch):
    monkeypatch.delenv("GMAIL_IMAP_FEATURES", raising=False)
    assert FULL not in gapi.setup_state()["scopes"]
    monkeypatch.setenv("GMAIL_IMAP_FEATURES", "gmail_imap")
    assert FULL in gapi.setup_state()["scopes"]


# ── asking for it ────────────────────────────────────────────────────────────

def test_not_released_means_no_consent_screen(client, world, monkeypatch):  # noqa: F811
    monkeypatch.delenv("GMAIL_IMAP_FEATURES", raising=False)
    aid = mailbox(client, world)
    r = ask_imap(client, aid)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.imap_disabled"


def test_it_is_asked_alone_with_the_acknowledgement_on_an_account_that_reads_mail(client, world, released):  # noqa: F811
    aid = mailbox(client, world)
    r = ask_imap(client, aid)
    assert r.status_code == 200 and scopes_of(r.json()["url"]) == ["openid", "email", FULL]     # nothing else, incremental
    q = parse_qs(r.json()["url"].split("?", 1)[1])
    assert q["include_granted_scopes"] == ["true"] and q["access_type"] == ["offline"]
    assert ask_imap(client, aid, acknowledge=False).headers["X-Error-Code"] == "google.imap_ack"
    assert ask_imap(client, aid, acknowledge="yes").headers["X-Error-Code"] == "google.imap_ack"
    for bundle in (["gmail_imap", "gmail_readonly"], ["gmail_imap", "calendar_mirror"], ["gmail_imap", "gmail_send"]):
        b = ask_imap(client, aid, features=bundle)
        assert b.status_code == 422 and b.headers["X-Error-Code"] == "google.imap_alone"


def test_it_is_never_asked_on_a_new_account_or_one_without_mail(client, world, released):  # noqa: F811
    r = connect(client, body={"features": ["gmail_imap"], "acknowledge": True})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "google.account_required"
    link(client, world)                                                      # calendar only: no mail feature
    aid = world.store.accounts_of("bob")[0]["id"]
    r = ask_imap(client, aid)
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "google.account_required"


def test_a_plain_reconnect_never_re_asks_the_full_scope(client, world, released):  # noqa: F811
    aid = mailbox(client, world)
    enable_imap(client, world, aid)
    assert "gmail_imap" in world.store.features_of(aid)
    r = connect(client, body={"account_id": aid})                            # «Reconnect»: no features sent
    assert FULL not in scopes_of(r.json()["url"])
    assert scopes_of(r.json()["url"]) == ["openid", "email", CAL, GMAIL]       # what it already had, no more


def test_enabling_adds_the_feature_and_keeps_everything_else(client, world, released):  # noqa: F811
    aid = mailbox(client, world)
    _, done = enable_imap(client, world, aid)
    assert done.status_code == 200, done.text
    b = done.json()
    assert set(b["features"]) == {"calendar_mirror", "gmail_readonly", "gmail_imap"}
    assert b["imap"]["allowed"] is True and b["imap"]["granted"] is True and "permanently delete" in b["imap"]["notice"]
    assert len(world.store.accounts_of("bob")) == 1


def test_unticked_full_scope_is_said_clearly_changes_nothing_and_revokes_nothing(client, world, released):  # noqa: F811
    aid = mailbox(client, world)
    before = dict(world.store.accounts_of("bob")[0])
    _, done = enable_imap(client, world, aid, scope=BOTH)                    # Google returns the old grant only
    assert done.status_code == 409 and done.headers["X-Error-Code"] == "google.gmail_imap_not_granted"
    assert world.store.accounts_of("bob")[0]["scopes"] == before["scopes"]
    assert "gmail_imap" not in world.store.features_of(aid) and world.revoked == []
    assert client.post(f"/v1/internal/google/mail/bob/{aid}/imap-token", headers=SVC).status_code == 403


# ── the token route: three gates ─────────────────────────────────────────────

def test_token_needs_all_three_gates(client, world, released, monkeypatch):  # noqa: F811
    aid = mailbox(client, world)
    url = f"/v1/internal/google/mail/bob/{aid}/imap-token"
    t = client.post(url, headers=SVC)                                        # the person has not enabled it
    assert t.status_code == 403 and t.headers["X-Error-Code"] == "google.imap_not_enabled"
    enable_imap(client, world, aid)
    ok = client.post(url, headers=SVC)
    assert ok.status_code == 200 and ok.headers["Cache-Control"] == "no-store" and RT_BOB not in ok.text
    assert ok.json()["access_token"] == "ya29.fresh" and 60 <= ok.json()["expires_in"] <= 3600
    monkeypatch.delenv("GMAIL_IMAP_FEATURES")                                # the operator pulls it back
    assert client.post(url, headers=SVC).status_code == 403
    monkeypatch.setenv("GMAIL_IMAP_FEATURES", "gmail_imap")
    acc = world.store.accounts_of("bob")[0]
    world.store.accs[aid]["scopes"] = " ".join(s for s in acc["scopes"].split() if s != FULL)   # Google no longer grants it
    assert client.post(url, headers=SVC).status_code == 403


def test_token_is_internal_and_owner_scoped(client, world, released):  # noqa: F811
    aid = mailbox(client, world)
    enable_imap(client, world, aid)
    url = f"/v1/internal/google/mail/bob/{aid}/imap-token"
    for who in ("no-token", "bob-token", "oidc-bob"):
        assert client.post(url, headers=CALLERS[who]).status_code in (401, 403)
    assert client.post(f"/v1/internal/google/mail/alice/{aid}/imap-token", headers=SVC).status_code == 403


def test_token_is_asked_with_exactly_the_full_scope_and_cached_apart(client, world, released):  # noqa: F811
    aid = mailbox(client, world)
    enable_imap(client, world, aid)
    url = f"/v1/internal/google/mail/bob/{aid}/imap-token"
    assert client.post(url, headers=SVC).status_code == 200
    forms = _refresh_forms(world)
    assert forms[-1]["scope"] == FULL and forms[-1]["refresh_token"] == RT_BOB
    n = len(forms)
    client.post(url, headers=SVC)
    assert len(_refresh_forms(world)) == n                                   # cached under its own key
    client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC)   # the REST token stays a separate, narrow one
    assert _refresh_forms(world)[-1]["scope"] == GMAIL


def _refuse_subset(world, monkeypatch):  # noqa: F811
    orig = world.handler

    def handler(req):
        if str(req.url).startswith(gapi.TOKEN_URL) and b"scope=" in req.content and b"refresh_token" in req.content:
            world.requests.append(req)
            return httpx.Response(400, json={"error": "invalid_scope"})
        return orig(req)
    monkeypatch.setattr(gapi, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_the_full_token_never_falls_back_to_an_unscoped_token(client, world, released, monkeypatch):  # noqa: F811
    aid = mailbox(client, world)
    enable_imap(client, world, aid)
    gapi._ACCESS.clear()
    _refuse_subset(world, monkeypatch)
    n = len(_refresh_forms(world))
    r = client.post(f"/v1/internal/google/mail/bob/{aid}/imap-token", headers=SVC)
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "google.scope_missing"
    assert not [f for f in _refresh_forms(world)[n:] if "scope" not in f]    # no unscoped refresh was attempted


def test_once_the_full_scope_is_granted_the_rest_token_does_not_fall_back_either(client, world, released, monkeypatch):  # noqa: F811
    aid = mailbox(client, world)
    enable_imap(client, world, aid)
    gapi._ACCESS.clear()
    _refuse_subset(world, monkeypatch)
    n = len(_refresh_forms(world))
    r = client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC)
    assert r.status_code == 403                                              # an unscoped token would carry the full scope
    assert not [f for f in _refresh_forms(world)[n:] if "scope" not in f]


def test_a_revoked_grant_says_needs_reauth(client, world, released):  # noqa: F811
    aid = mailbox(client, world)
    enable_imap(client, world, aid)
    world.refresh_error = "invalid_grant"
    gapi._ACCESS.clear()
    r = client.post(f"/v1/internal/google/mail/bob/{aid}/imap-token", headers=SVC)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.needs_reauth"


def test_throttling_is_a_429_with_retry_after(client, world, released, monkeypatch):  # noqa: F811
    aid = mailbox(client, world)
    enable_imap(client, world, aid)

    async def slow(account_id, refresh, scope="", **kw):
        raise gapi.RateLimited(42)
    monkeypatch.setattr(gapi, "access_token", slow)
    r = client.post(f"/v1/internal/google/mail/bob/{aid}/imap-token", headers=SVC)
    assert r.status_code == 429 and r.headers["Retry-After"] == "42"


# ── accounts list, stop ──────────────────────────────────────────────────────

def test_imap_accounts_list_has_ids_only_and_needs_the_service_token(client, world, released, monkeypatch):  # noqa: F811
    aid = mailbox(client, world)
    assert client.get("/v1/internal/google/mail/imap-accounts", headers=SVC).json() == {"users": {}}
    enable_imap(client, world, aid)
    r = client.get("/v1/internal/google/mail/imap-accounts", headers=SVC)
    assert r.json() == {"users": {"bob": [aid]}} and "@" not in r.text
    assert client.get("/v1/internal/google/mail/imap-accounts", headers=CALLERS["bob-token"]).status_code in (401, 403)
    monkeypatch.delenv("GMAIL_IMAP_FEATURES")
    assert client.get("/v1/internal/google/mail/imap-accounts", headers=SVC).json() == {"users": {}}


def test_stop_imap_keeps_rest_mail_and_says_google_keeps_the_permission(client, world, released):  # noqa: F811
    aid = mailbox(client, world)
    enable_imap(client, world, aid)
    r = client.delete(f"/v1/users/bob/google/accounts/{aid}/mail/imap", headers=OWN)
    assert r.status_code == 200 and r.json()["permission_remains_at_google"] is True
    assert "gmail_imap" not in r.json()["features"] and r.json()["mail"]["allowed"] is True
    assert r.json()["imap"]["enabled"] is False and r.json()["imap"]["granted"] is True
    assert client.post(f"/v1/internal/google/mail/bob/{aid}/imap-token", headers=SVC).status_code == 403
    assert client.delete(f"/v1/users/bob/google/accounts/{aid}/mail/imap", headers=CALLERS["oidc-alice"]).status_code == 403


def test_stop_mail_access_also_stops_imap(client, world, released):  # noqa: F811
    aid = mailbox(client, world)
    enable_imap(client, world, aid)
    client.delete(f"/v1/users/bob/google/accounts/{aid}/mail", headers=OWN)
    assert "gmail_imap" not in world.store.features_of(aid)
    assert client.post(f"/v1/internal/google/mail/bob/{aid}/imap-token", headers=SVC).status_code == 403


def test_nothing_logs_a_token(client, world, released, caplog):  # noqa: F811
    aid = mailbox(client, world)
    enable_imap(client, world, aid)
    with caplog.at_level("DEBUG"):
        client.post(f"/v1/internal/google/mail/bob/{aid}/imap-token", headers=SVC)
    assert "ya29" not in caplog.text and RT_BOB not in caplog.text


def test_the_full_scope_literal_lives_in_one_source_file_only():
    """Everything else refers to `gapi.GMAIL_FULL`; brain-assist never names the scope (the token route decides)."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    hits = []
    for base in ("eri-brain-api/brain_api", "eri-brain-api/server.py", "brain-assist/assist", "eri-brain-dashboard/js"):
        p = root / base
        for f in ([p] if p.is_file() else [x for x in p.rglob("*") if x.suffix in (".py", ".js", ".mjs")]):
            if "https://mail.google.com" in f.read_text(errors="replace"):
                hits.append(str(f.relative_to(root)))
    # google_api.py defines it; google_mail_imap.py names it in its docstring (documentation, not a request)
    assert sorted(hits) == ["eri-brain-api/brain_api/google_api.py", "eri-brain-api/brain_api/google_mail_imap.py"], hits
