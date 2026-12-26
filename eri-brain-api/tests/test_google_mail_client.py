# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M5: the dedicated Google OAuth client for Gmail (SPEC §941, roadmap M5).

Two clients: the default one (calendar, Drive) and the ERI Mail client (`GOOGLE_MAIL_OAUTH_CLIENT_*`) that owns every
`gmail_*` feature. A refresh token belongs to ONE client, so the mail grant keeps its own sealed token beside the calendar's.
These tests pin: nothing changes while the mail variables are unset; each consent goes through its own client (id, secret,
audience check); a mail consent never rewrites the calendar's scopes or token; the token mint refreshes with the matching
client and falls back to the default client for an account connected before; a mixed consent is refused; disconnect ends both
grants; no secret value in any answer. Fake Google, invented people and client ids, no network."""
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from conftest import CALLERS, bearer, T_SERVICE
from brain_api import google_api as gapi
import test_google_connect as tgc
from test_google_connect import CID, RT_BOB, SECRET, connect, finish, link, world  # noqa: F401,F811  (fixtures)
from test_google_gmail import BOTH, GMAIL, GMAIL_SCOPES, SVC, _refresh_forms  # noqa: F401

MCID = "mail-client-777.apps.googleusercontent.com"
MSECRET = "GOCSPX-mail-client-secret"
RT_MAIL = "1//mail-client-refresh-of-bob-CCCC"


@pytest.fixture
def mail_world(world, monkeypatch):  # noqa: F811
    """`world`, plus the ERI Mail client: the fake Google answers for either client and records which one asked."""
    monkeypatch.setenv("GOOGLE_MAIL_OAUTH_CLIENT_ID", MCID)
    monkeypatch.setenv("GOOGLE_MAIL_OAUTH_CLIENT_SECRET", MSECRET)
    world.forms = []
    world.asked = []                                   # (client_id, grant_type) of every token-endpoint call
    holder = {"aud": CID}
    inner = world.handler

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url).startswith(gapi.TOKEN_URL):
            f = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
            ok = (f["client_id"], f["client_secret"]) in ((CID, SECRET), (MCID, MSECRET))
            assert ok, "a client id paired with the other client's secret"
            world.asked.append((f["client_id"], f["grant_type"]))
            world.forms.append(f)
            holder["aud"] = f["client_id"]
            if f["client_id"] == MCID:                 # answer as the one fake Google the existing tests know
                body = req.content.decode().replace(MCID, CID).replace(MSECRET, SECRET)
                req = httpx.Request(req.method, req.url, content=body.encode(), headers={"content-type": req.headers["content-type"]})
        return inner(req)

    monkeypatch.setattr(gapi, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(tgc, "_idtoken", lambda sub, email, aud=None: tgc.__dict__["_orig_idtoken"](sub, email, holder["aud"]))
    return world


@pytest.fixture(autouse=True)
def _orig_idtoken():
    if "_orig_idtoken" not in tgc.__dict__:
        tgc._orig_idtoken = tgc._idtoken
    yield


def _qs(r):
    return parse_qs(urlsplit(r.json()["url"]).query)


def _mail_connect(client, body=None):
    return connect(client, body={"features": ["gmail_readonly"], **(body or {})})


def test_without_the_mail_client_everything_goes_through_the_default_one(client, world):  # noqa: F811
    assert gapi.profile_for(["gmail_readonly"]) == "" and gapi.profile_for(["calendar_mirror", "gmail_send"]) == ""
    r = _mail_connect(client)
    assert _qs(r)["client_id"] == [CID]
    world.plan["scope"] = GMAIL_SCOPES
    done = finish(client, r.json()["state"])
    assert done.status_code == 200
    acc = world.store.accounts_of("bob")[0]
    from brain_api import google_store as gst
    assert set(gst.open_secrets(acc, tgc.gc._ring())) == {"refresh_token", "email_secret"}      # no mail token appears
    assert client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()["mail_client"] is False


def test_the_setup_page_reports_whether_the_mail_client_is_set_and_never_a_value(client, mail_world):  # noqa: F811
    r = client.get("/v1/google/setup", headers=CALLERS["oidc-admin"] if "oidc-admin" in CALLERS else CALLERS["oidc-bob"])
    if r.status_code == 200:
        assert r.json()["mail_client_id_set"] is True and r.json()["mail_client_secret_set"] is True
        assert r.json()["mail_client_available"] is True
        for v in (MCID, MSECRET, SECRET):
            assert v not in r.text
    st = gapi.setup_state()
    assert st["mail_client_available"] and MSECRET not in str(st)


def test_a_gmail_consent_uses_the_mail_client_and_a_calendar_consent_the_default(client, mail_world):  # noqa: F811
    assert _qs(_mail_connect(client))["client_id"] == [MCID]
    assert _qs(connect(client))["client_id"] == [CID]
    assert _qs(connect(client, body={"features": ["drive_readonly"]}))["client_id"] == [CID]


def test_a_consent_mixing_mail_and_calendar_is_refused(client, mail_world):  # noqa: F811
    r = connect(client, body={"features": ["calendar_mirror", "gmail_readonly"]})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "google.mixed_clients"


def test_the_mail_flow_exchanges_with_the_mail_client_and_checks_that_audience(client, mail_world):  # noqa: F811
    mail_world.plan.update(scope=GMAIL_SCOPES, refresh=RT_MAIL)
    r = _mail_connect(client)
    assert finish(client, r.json()["state"]).status_code == 200
    assert (MCID, "authorization_code") in mail_world.asked and (CID, "authorization_code") not in mail_world.asked


def test_an_id_token_for_the_other_client_is_refused_on_the_mail_flow(client, mail_world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gapi, "_id_claims", lambda t: {"iss": "https://accounts.google.com", "aud": CID, "sub": "sub-bob", "email": "bob@gmail.example"})
    mail_world.plan.update(scope=GMAIL_SCOPES, refresh=RT_MAIL)
    done = finish(client, _mail_connect(client).json()["state"])
    assert done.status_code == 502 and done.headers["X-Error-Code"] == "google.bad_identity"
    assert not mail_world.store.accounts_of("bob")


def _link_both(client, world):  # noqa: F811
    """Calendar through the default client (RT_BOB), then Gmail through the mail client (RT_MAIL), one Google account."""
    link(client, world)
    acc = world.store.accounts_of("bob")[0]
    world.plan.update(scope=GMAIL_SCOPES, refresh=RT_MAIL)
    r = _mail_connect(client, {"account_id": acc["id"]})
    assert r.status_code == 200, r.text
    done = finish(client, r.json()["state"])
    assert done.status_code == 200, done.text
    return acc["id"]


def test_a_mail_consent_keeps_the_calendar_token_and_scopes(client, mail_world):  # noqa: F811
    from brain_api import google_store as gst
    aid = _link_both(client, mail_world)
    acc = mail_world.store.accounts_of("bob")[0]
    sec = gst.open_secrets(acc, tgc.gc._ring())
    assert sec["refresh_token"] == RT_BOB and sec["refresh_token_mail"] == RT_MAIL
    fs = mail_world.store.feature_scopes(aid)
    assert tgc.CAL in fs["calendar_mirror"].split() and GMAIL not in fs["calendar_mirror"].split()      # the calendar's record is untouched
    assert GMAIL in fs["gmail_readonly"].split()


def test_the_token_mint_refreshes_with_the_matching_client(client, mail_world):  # noqa: F811
    aid = _link_both(client, mail_world)
    mail_world.asked.clear()
    r = client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC)
    assert r.status_code == 200 and mail_world.asked == [(MCID, "refresh_token")]
    f = mail_world.forms[-1]
    assert f["refresh_token"] == RT_MAIL and f["client_id"] == MCID and f["client_secret"] == MSECRET


def test_an_account_connected_before_the_mail_client_keeps_working_on_the_default_client(client, mail_world, monkeypatch):  # noqa: F811
    monkeypatch.delenv("GOOGLE_MAIL_OAUTH_CLIENT_ID")
    monkeypatch.delenv("GOOGLE_MAIL_OAUTH_CLIENT_SECRET")
    link(client, mail_world)
    acc = mail_world.store.accounts_of("bob")[0]
    mail_world.plan["scope"] = tgc.ALL_SCOPES + " " + GMAIL
    r = connect(client, body={"account_id": acc["id"], "features": ["gmail_readonly"]})
    assert finish(client, r.json()["state"]).status_code == 200
    monkeypatch.setenv("GOOGLE_MAIL_OAUTH_CLIENT_ID", MCID)                 # the operator now sets the mail client
    monkeypatch.setenv("GOOGLE_MAIL_OAUTH_CLIENT_SECRET", MSECRET)
    gapi._ACCESS.clear()
    mail_world.asked.clear()
    t = client.post(f"/v1/internal/google/mail/bob/{acc['id']}/token", headers=SVC)
    assert t.status_code == 200 and mail_world.asked == [(CID, "refresh_token")]        # the old grant, the old client


def test_access_tokens_of_the_two_clients_are_cached_apart(client, mail_world):  # noqa: F811
    aid = _link_both(client, mail_world)
    client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC)
    keys = [k for k in gapi._ACCESS if k.startswith(aid)]
    assert any("|mail|" in k for k in keys)
    gapi.forget_access(aid)
    assert not [k for k in gapi._ACCESS if k.startswith(aid)]


def test_a_refused_mail_grant_does_not_park_the_calendar(client, mail_world):  # noqa: F811
    aid = _link_both(client, mail_world)
    gapi._ACCESS.clear()
    mail_world.refresh_error = "invalid_grant"
    t = client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC)
    assert t.status_code == 409 and t.headers["X-Error-Code"] == "google.needs_reauth"
    assert mail_world.store.accounts_of("bob")[0]["needs_reauth"] is False          # the calendar grant still works


def test_a_mail_only_account_whose_grant_is_refused_is_flagged(client, mail_world):  # noqa: F811
    mail_world.plan.update(scope=GMAIL_SCOPES, refresh=RT_MAIL)
    aid = finish(client, _mail_connect(client).json()["state"]).json()["id"]
    gapi._ACCESS.clear()
    mail_world.refresh_error = "invalid_grant"
    assert client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC).status_code == 409
    assert mail_world.store.accounts_of("bob")[0]["needs_reauth"] is True


def test_disconnect_ends_both_grants_and_answers_carry_no_secret(client, mail_world):  # noqa: F811
    aid = _link_both(client, mail_world)
    r = client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"])
    for v in (RT_BOB, RT_MAIL, MSECRET, SECRET, "sbenc:"):
        assert v not in r.text
    d = client.delete(f"/v1/users/bob/google/accounts/{aid}", headers=CALLERS["oidc-bob"])
    assert d.json()["revoked"] is True and set(mail_world.revoked) == {RT_BOB, RT_MAIL}
    assert not mail_world.store.accounts_of("bob")


# ── an account that already reads Gmail on the default client, then a mail-client consent for a SUBSET ──────────────────────

SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
ONLY_SEND = f"openid https://www.googleapis.com/auth/userinfo.email {SEND_SCOPE}"


def _reader_on_the_default_client(client, world, monkeypatch, imap=False):  # noqa: F811
    """Bob reads Gmail (and maybe IMAP) through the FIRST client; the mail client is not configured yet."""
    monkeypatch.delenv("GOOGLE_MAIL_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_MAIL_OAUTH_CLIENT_SECRET", raising=False)
    link(client, world)
    acc = world.store.accounts_of("bob")[0]
    world.plan["scope"] = BOTH
    r = connect(client, body={"account_id": acc["id"], "features": ["gmail_readonly"]})
    assert finish(client, r.json()["state"]).status_code == 200
    if imap:
        monkeypatch.setenv("GMAIL_IMAP_FEATURES", "gmail_imap")
        r = connect(client, body={"account_id": acc["id"], "features": ["gmail_imap"], "acknowledge": True})
        world.plan.update(scope=BOTH + " https://mail.google.com/", refresh="")
        assert finish(client, r.json()["state"]).status_code == 200
    monkeypatch.setenv("GOOGLE_MAIL_OAUTH_CLIENT_ID", MCID)                   # the operator now sets the mail client
    monkeypatch.setenv("GOOGLE_MAIL_OAUTH_CLIENT_SECRET", MSECRET)
    gapi._ACCESS.clear()
    return acc["id"]


def _mail_client_consent(client, world, aid, features):  # noqa: F811
    world.plan.update(scope=ONLY_SEND, refresh=RT_MAIL)         # a first grant on the new client holds ONLY what was asked
    r = connect(client, body={"account_id": aid, "features": features})
    assert r.status_code == 200, r.text
    done = finish(client, r.json()["state"])
    assert done.status_code == 200, done.text


def test_a_first_mail_client_consent_for_a_subset_keeps_reading_gmail_working(client, mail_world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GMAIL_WRITE_FEATURES", "gmail_send")
    aid = _reader_on_the_default_client(client, mail_world, monkeypatch)
    _mail_client_consent(client, mail_world, aid, ["gmail_send"])
    assert client.get("/v1/internal/google/mail/accounts", headers=SVC).json()["users"]["bob"][0]["id"] == aid     # still a mailbox
    mail_world.asked.clear()
    t = client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC)                  # read: the grant that HAS gmail.readonly
    assert t.status_code == 200 and mail_world.asked == [(CID, "refresh_token")]
    s = client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC, json={"use": "send"})
    assert s.status_code == 200 and mail_world.asked[-1] == (MCID, "refresh_token")             # send: the new client's grant
    fs = mail_world.store.feature_scopes(aid)
    assert GMAIL in fs["gmail_readonly"].split() and SEND_SCOPE in fs["gmail_send"].split()


def test_a_first_mail_client_consent_for_a_subset_keeps_imap_working(client, mail_world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GMAIL_WRITE_FEATURES", "gmail_send")
    aid = _reader_on_the_default_client(client, mail_world, monkeypatch, imap=True)
    _mail_client_consent(client, mail_world, aid, ["gmail_send"])
    fs = mail_world.store.feature_scopes(aid)
    assert "https://mail.google.com/" in fs["gmail_imap"].split()                                 # the IMAP record was not overwritten
    mail_world.asked.clear()
    t = client.post(f"/v1/internal/google/mail/bob/{aid}/imap-token", headers=SVC)
    assert t.status_code == 200 and mail_world.asked == [(CID, "refresh_token")]                  # strict, on the grant that holds it
