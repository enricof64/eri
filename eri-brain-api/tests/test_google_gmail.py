# SPDX-License-Identifier: MPL-2.0
"""«Read my Gmail» on the calendar's Google connection (SPEC §824): scopes, incremental consent,
granular consent, reauth, the internal token route, and the read-only pins. Fake Google, no network."""
from urllib.parse import parse_qs, urlsplit


from conftest import CALLERS, T_SERVICE, bearer

from brain_api import google_api as gapi
from test_google_connect import (ALL_SCOPES, CAL, RT_BOB, connect, finish, link, world)  # noqa: F401,F811  (fixtures)

GMAIL = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_SCOPES = f"openid https://www.googleapis.com/auth/userinfo.email {GMAIL}"
BOTH = f"{ALL_SCOPES} {GMAIL}"
WRITE = {"gmail_modify": "https://www.googleapis.com/auth/gmail.modify",
         "gmail_compose": "https://www.googleapis.com/auth/gmail.compose",
         "gmail_send": "https://www.googleapis.com/auth/gmail.send",
         "gmail_settings": "https://www.googleapis.com/auth/gmail.settings.basic"}
# never asked, even though the owner approved the write scopes: insert/import, labels-only, add-ons.
# The full-mailbox scope (permanent delete + IMAP) is ALSO forbidden everywhere except the one separate opt-in feature
# `gmail_imap` (owner decision 2026-12-23, see test_google_gmail_imap.py): FULL_SCOPE below.
FULL_SCOPE = "https://mail.google.com/"
FORBIDDEN = ("https://www.googleapis.com/auth/gmail.insert",
             "https://www.googleapis.com/auth/gmail.labels", "https://www.googleapis.com/auth/gmail.addons.current.action.compose")
SVC = bearer(T_SERVICE)


def scopes_of(url):
    return parse_qs(urlsplit(url).query)["scope"][0].split()


def add_mail(client, world, scope=BOTH, **kw):  # noqa: F811
    """Bob, already linked for the calendar, asks for Gmail on the same account (incremental)."""
    acc = world.store.accounts_of("bob")[0]
    r = connect(client, body={"account_id": acc["id"], "features": ["gmail_readonly"]})
    assert r.status_code == 200, r.text
    world.plan.update(scope=scope, **kw)
    return r, finish(client, r.json()["state"])


# ── scopes ───────────────────────────────────────────────────────────────────

def test_gmail_feature_asks_only_the_read_only_scope():
    assert gapi.FEATURES["gmail_readonly"] == (GMAIL,)
    assert gapi.scopes_for(["gmail_readonly"]) == ["openid", "email", GMAIL]


def test_gmail_scopes_are_exactly_the_approved_set():
    every = {s for f, v in gapi.FEATURES.items() if f != "gmail_imap" for s in v if "gmail" in s}
    assert every == {GMAIL, *WRITE.values()}
    for bad in FORBIDDEN:
        assert all(bad != s for v in gapi.FEATURES.values() for s in v)
    # the full-mailbox scope: in exactly one feature, which is not one of the five Gmail features and not in any bundle
    full = [(f, s) for f, v in gapi.FEATURES.items() for s in v if s.rstrip("/").endswith("mail.google.com")]
    assert full == [("gmail_imap", FULL_SCOPE)]
    assert "gmail_imap" not in gapi.GMAIL_MAIL_FEATURES and "gmail_imap" not in WRITE
    assert FULL_SCOPE not in gapi.scopes_for(list(gapi.GMAIL_MAIL_FEATURES))
    for f, sc in WRITE.items():
        assert gapi.FEATURES[f] == (sc,) and f in gapi.OPTIONAL_FEATURES
    assert "gmail_readonly" not in gapi.OPTIONAL_FEATURES


def test_write_features_are_off_until_the_operator_releases_them(monkeypatch):
    monkeypatch.delenv("GMAIL_WRITE_FEATURES", raising=False)
    assert not any(gapi.write_enabled(f) for f in WRITE) and not gapi.write_enabled("gmail_readonly")
    monkeypatch.setenv("GMAIL_WRITE_FEATURES", "gmail_modify, gmail_send")
    assert gapi.write_enabled("gmail_modify") and gapi.write_enabled("gmail_send")
    assert not gapi.write_enabled("gmail_compose") and not gapi.write_enabled("calendar_twoway")


def test_consent_screen_asks_every_mail_feature_at_once():
    sc = gapi.scopes_for(list(gapi.GMAIL_MAIL_FEATURES))
    assert sc[:2] == ["openid", "email"] and {GMAIL, *WRITE.values()} <= set(sc)


def test_unticked_write_scopes_do_not_fail_the_connection_and_are_not_enabled(client, world):  # noqa: F811
    from brain_api import google_connect as gc
    asked = ["gmail_readonly", "gmail_modify", "gmail_send"]
    granted = f"openid email {GMAIL} {WRITE['gmail_modify']}"          # send was unticked
    required = [f for f in asked if f not in gapi.OPTIONAL_FEATURES]
    assert gapi.missing_scopes(granted, required) == []
    on = [f for f in asked if f in gapi.OPTIONAL_FEATURES and not gapi.missing_scopes(granted, [f])]
    assert on == ["gmail_modify"] and gc.gapi is gapi


def test_incremental_url_asks_only_the_new_scope_and_keeps_the_old_grant(client, world):  # noqa: F811
    link(client, world)
    r, _ = add_mail(client, world)
    q = parse_qs(urlsplit(r.json()["url"]).query)
    assert q["scope"][0].split() == ["openid", "email", GMAIL]            # NOT the calendar again
    assert q["include_granted_scopes"] == ["true"] and q["login_hint"] == ["bob@gmail.example"]
    assert q["access_type"] == ["offline"]


def test_new_gmail_only_account_never_asks_for_calendar(client, world):  # noqa: F811
    world.plan["scope"] = GMAIL_SCOPES
    r = connect(client, body={"features": ["gmail_readonly"]})
    assert scopes_of(r.json()["url"]) == ["openid", "email", GMAIL]
    done = finish(client, r.json()["state"])
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["features"] == ["gmail_readonly"] and body["calendars"] == [] and body["calendar_on"] is False
    assert {k: v for k, v in body["mail"].items() if k != "write"} == {"enabled": True, "granted": True, "allowed": True}
    assert not [x for x in world.requests if "calendar" in str(x.url)]    # no calendarList call, no 403 noise


# ── incremental and granular consent ────────────────────────────────────────

def test_incremental_consent_adds_mail_and_keeps_the_calendar(client, world):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["features"] == ["calendar_mirror", "gmail_readonly"]
    assert body["mail"]["allowed"] is True and set(body["scopes"]) >= {CAL, GMAIL}
    assert len(world.store.accounts_of("bob")) == 1


def test_an_existing_account_is_not_asked_again_for_the_calendar(client, world):  # noqa: F811
    r = link(client, world)
    assert {k: v for k, v in r.json()["mail"].items() if k != "write"} == {"enabled": False, "granted": False, "allowed": False}     # nothing until asked
    _, done = add_mail(client, world)
    assert done.json()["features"].count("calendar_mirror") == 1


def test_unticked_gmail_is_said_clearly_and_changes_nothing(client, world):  # noqa: F811
    link(client, world)
    before = dict(world.store.accounts_of("bob")[0])
    _, done = add_mail(client, world, scope=ALL_SCOPES, refresh="")        # Google returns only the old grant
    assert done.status_code == 409 and done.headers["X-Error-Code"] == "google.gmail_not_granted"
    assert "tick" in done.json()["detail"] and "Gmail" in done.json()["detail"]
    acc = world.store.accounts_of("bob")[0]
    assert acc["scopes"] == before["scopes"] and world.store.features_of(acc["id"]) == ["calendar_mirror"]
    assert world.revoked == []                                            # the calendar connection survives
    st = client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()["accounts"][0]
    assert st["mail"]["enabled"] is False and st["needs_reauth"] is False


def test_unticked_gmail_on_a_new_account_ends_that_grant(client, world):  # noqa: F811
    world.plan["scope"] = "openid https://www.googleapis.com/auth/userinfo.email"
    r = connect(client, body={"features": ["gmail_readonly"]})
    done = finish(client, r.json()["state"])
    assert done.status_code == 409 and done.headers["X-Error-Code"] == "google.gmail_not_granted"
    assert not world.store.accounts_of("bob") and world.revoked == [RT_BOB]


def test_reconnect_of_a_mail_only_account_asks_for_mail_not_the_calendar(client, world):  # noqa: F811
    world.plan["scope"] = GMAIL_SCOPES
    acc_id = finish(client, connect(client, body={"features": ["gmail_readonly"]}).json()["state"]).json()["id"]
    r = connect(client, body={"account_id": acc_id})                       # «Reconnect»: no features sent
    assert scopes_of(r.json()["url"]) == ["openid", "email", GMAIL]


def test_reconnect_of_a_calendar_account_is_unchanged(client, world):  # noqa: F811
    acc_id = link(client, world).json()["id"]
    r = connect(client, body={"account_id": acc_id})
    assert scopes_of(r.json()["url"]) == ["openid", "email", CAL]


# ── stop mail / disconnect ──────────────────────────────────────────────────

def test_stop_mail_access_keeps_the_calendar_and_says_google_keeps_the_permission(client, world):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)
    aid = done.json()["id"]
    r = client.delete(f"/v1/users/bob/google/accounts/{aid}/mail", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200 and r.json()["permission_remains_at_google"] is True
    assert r.json()["features"] == ["calendar_mirror"] and r.json()["mail"]["enabled"] is False
    assert world.revoked == []
    t = client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC)
    assert t.status_code == 403 and t.headers["X-Error-Code"] == "google.mail_not_enabled"


def test_stop_mail_is_self_only(client, world):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)
    r = client.delete(f"/v1/users/bob/google/accounts/{done.json()['id']}/mail", headers=CALLERS["oidc-alice"])
    assert r.status_code == 403


def test_disconnect_revokes_the_whole_grant(client, world):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)
    r = client.delete(f"/v1/users/bob/google/accounts/{done.json()['id']}", headers=CALLERS["oidc-bob"])
    assert r.json()["revoked"] is True and world.revoked == [RT_BOB]
    assert not world.store.accounts_of("bob")


# ── the internal routes brain-assist uses ───────────────────────────────────

def test_internal_accounts_list_has_no_token_and_needs_the_service_token(client, world):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)
    aid = done.json()["id"]
    r = client.get("/v1/internal/google/mail/accounts", headers=SVC)
    assert r.status_code == 200
    assert r.json() == {"users": {"bob": [{"id": aid, "email": "bob@gmail.example", "needs_reauth": False, "can": []}]}}
    for secret in (RT_BOB, "ya29", "sbenc:"):
        assert secret not in r.text
    for who in ("no-token", "bob-token"):
        assert client.get("/v1/internal/google/mail/accounts", headers=CALLERS[who]).status_code in (401, 403)


def test_a_calendar_only_account_is_not_a_mailbox(client, world):  # noqa: F811
    link(client, world)
    assert client.get("/v1/internal/google/mail/accounts", headers=SVC).json() == {"users": {}}
    aid = world.store.accounts_of("bob")[0]["id"]
    t = client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC)
    assert t.status_code == 403 and t.headers["X-Error-Code"] == "google.mail_not_enabled"


def test_token_route_gives_a_short_lived_access_token_never_the_refresh_token(client, world):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)
    r = client.post(f"/v1/internal/google/mail/bob/{done.json()['id']}/token", headers=SVC)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert r.json()["access_token"] == "ya29.fresh" and 60 <= r.json()["expires_in"] <= 3600
    assert RT_BOB not in r.text


def test_token_route_is_scoped_to_the_owner_of_the_account(client, world):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)
    r = client.post(f"/v1/internal/google/mail/alice/{done.json()['id']}/token", headers=SVC)
    assert r.status_code == 403


def test_revoked_grant_flags_needs_reauth_and_says_so(client, world):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)
    aid = done.json()["id"]
    world.refresh_error = "invalid_grant"                                   # the person removed ERI at Google
    gapi._ACCESS.clear()
    r = client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.needs_reauth"
    st = client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()["accounts"][0]
    assert st["needs_reauth"] is True and st["reauth_reason"] == "invalid_grant"
    again = client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC)
    assert again.status_code == 409                                         # no call to Google while flagged


def test_google_throttling_is_a_429_with_retry_after(client, world, monkeypatch):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)

    async def slow(account_id, refresh, scope=""):
        raise gapi.RateLimited(42)
    monkeypatch.setattr(gapi, "access_token", slow)
    r = client.post(f"/v1/internal/google/mail/bob/{done.json()['id']}/token", headers=SVC)
    assert r.status_code == 429 and r.headers["Retry-After"] == "42"


def test_status_shows_which_features_are_granted(client, world):  # noqa: F811
    link(client, world)
    add_mail(client, world)
    st = client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()
    assert "gmail_readonly" in st["features"]
    a = st["accounts"][0]
    assert a["calendar_on"] is True and a["mail"]["allowed"] is True and GMAIL in a["scopes"]


def _refresh_forms(g):
    from urllib.parse import parse_qs as pq
    return [{k: v[0] for k, v in pq(r.content.decode()).items()} for r in g.requests
            if str(r.url).startswith(gapi.TOKEN_URL) and b"grant_type=refresh_token" in r.content]


def test_the_mail_token_is_asked_for_the_mail_scope_only_and_cached_apart(client, world):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)
    aid = done.json()["id"]
    r = client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC)
    assert r.status_code == 200
    forms = _refresh_forms(world)
    assert forms and forms[-1]["scope"] == GMAIL and forms[-1]["refresh_token"] == RT_BOB
    n = len(forms)
    client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC)
    assert len(_refresh_forms(world)) == n                                  # cached under its own key
    assert gapi.access_expiry(aid, GMAIL) > gapi.access_expiry(aid, "")


def test_if_google_refuses_the_subset_the_normal_token_is_used(client, world, monkeypatch):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)
    orig = world.handler

    def handler(req):
        if str(req.url).startswith(gapi.TOKEN_URL) and b"scope=" in req.content and b"refresh_token" in req.content:
            world.requests.append(req)
            return __import__("httpx").Response(400, json={"error": "invalid_scope"})
        return orig(req)
    monkeypatch.setattr(gapi, "http_client", lambda: __import__("httpx").AsyncClient(
        transport=__import__("httpx").MockTransport(handler)))
    r = client.post(f"/v1/internal/google/mail/bob/{done.json()['id']}/token", headers=SVC)
    assert r.status_code == 200 and r.json()["access_token"] == "ya29.fresh"


def test_without_a_connector_key_or_client_the_list_is_empty_not_an_error(client, world, monkeypatch):  # noqa: F811
    link(client, world)
    add_mail(client, world)
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID")
    assert client.get("/v1/internal/google/mail/accounts", headers=SVC).json() == {"users": {}}
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "x")
    monkeypatch.delenv("CONNECTOR_KEY_FILE")
    r = client.get("/v1/internal/google/mail/accounts", headers=SVC)
    assert r.status_code == 200 and r.json() == {"users": {}}
