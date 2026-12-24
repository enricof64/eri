# SPDX-License-Identifier: MPL-2.0
"""«Connect Microsoft» for ERI Mail (M7): the browser flow (authorization code + PKCE) and the device code flow against a FAKE
Microsoft identity platform (httpx MockTransport), token sealing, per-person isolation, the admin-consent message, refresh and
rotation, disconnect, and the internal token route. Invented tenant, client and tokens only.

The SQL layer is replaced by an in-memory double with the same signatures (`microsoft_store`).
"""
import base64
import hashlib
import json
import logging
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from conftest import CALLERS, T_SERVICE, bearer

from brain_core import connector_crypto as cc
from brain_api import microsoft_api as mapi
from brain_api import microsoft_store as mst

KEY = "k1:" + base64.urlsafe_b64encode(b"\x09" * 32).decode()
CID = "11111111-2222-3333-4444-555555555555"
SECRET = "fake~client~secret~value"
TID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
RT_BOB = "0.AAAAfake-refresh-token-of-bob"
RT_BOB2 = "0.AAAAfake-rotated-refresh-token-of-bob"
IMAP = "https://outlook.office.com/IMAP.AccessAsUser.All"
SEND = "https://outlook.office.com/SMTP.Send"
READ_SCOPE = f"{IMAP} openid profile email"
BOTH_SCOPE = f"{IMAP} {SEND} openid profile email"


def _idtoken(oid="oid-bob", email="bob@outlook.example", tid=TID, aud=CID, iss=None):
    body = base64.urlsafe_b64encode(json.dumps(
        {"iss": iss or f"https://login.microsoftonline.com/{tid}/v2.0", "aud": aud, "tid": tid, "oid": oid,
         "email": email}).encode()).rstrip(b"=")
    return "h." + body.decode() + ".s"


class FakeMicrosoft:
    """What the identity platform would answer."""

    def __init__(self):
        self.requests, self.exchanges, self.refreshes, self.device_polls = [], [], [], []
        self.plan = {"oid": "oid-bob", "email": "bob@outlook.example", "tid": TID, "refresh": RT_BOB, "scope": READ_SCOPE}
        self.error = None                  # (status, body) the next token call answers
        self.device_answers = []           # what successive device polls answer: "pending" | "slow_down" | "declined" | "expired" | "ok"
        self.rotate = ""
        self.interval = 5

    def _ok(self, scope=None):
        p = self.plan
        d = {"token_type": "Bearer", "scope": scope or p["scope"], "expires_in": 3599, "access_token": "EwAfake.access",
             "id_token": _idtoken(p["oid"], p["email"], p["tid"])}
        if p["refresh"]:
            d["refresh_token"] = p["refresh"]
        return httpx.Response(200, json=d)

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        url = str(req.url)
        assert url.startswith(f"https://login.microsoftonline.com/{mapi.tenant()}/oauth2/v2.0/"), url
        f = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        assert f["client_id"] == CID and "?" not in url
        if url.endswith("/devicecode"):
            return httpx.Response(200, json={"device_code": "DEVICE-CODE-SECRET", "user_code": "ABCD1234",
                                             "verification_uri": "https://microsoft.com/devicelogin", "expires_in": 900,
                                             "interval": self.interval, "message": "go"})
        if self.error:
            st, body = self.error
            return httpx.Response(st, json=body)
        g = f["grant_type"]
        if g == "authorization_code":
            self.exchanges.append(f)
            assert f["client_secret"] == SECRET
            if f["code"] == "bad":
                return httpx.Response(400, json={"error": "invalid_grant", "error_codes": [70000]})
            return self._ok()
        if g.endswith("device_code"):
            assert f["device_code"] == "DEVICE-CODE-SECRET" and "client_secret" not in f
            ans = self.device_answers.pop(0) if self.device_answers else "pending"
            self.device_polls.append(ans)
            if ans == "ok":
                return self._ok()
            return httpx.Response(400, json={"error": {"pending": "authorization_pending", "slow_down": "slow_down",
                                                       "declined": "authorization_declined", "expired": "expired_token"}[ans]})
        if g == "refresh_token":
            self.refreshes.append(f)
            d = {"token_type": "Bearer", "scope": f.get("scope", ""), "expires_in": 3599, "access_token": "EwAfake.fresh"}
            if self.rotate:
                d["refresh_token"] = self.rotate
            return httpx.Response(200, json=d)
        return httpx.Response(400, json={"error": "unsupported_grant_type"})


class MemStore:
    """In-memory twin of microsoft_store, same signatures."""

    def __init__(self):
        self.states, self.accs, self.clock = {}, {}, 1000.0

    def put_state(self, user_id, state, kind, verifier, features, account_id, sealed=None, interval_s=5, ttl_s=900):
        if sum(1 for v in self.states.values() if v["u"] == user_id) >= mst.MAX_PENDING_STATES:
            return False
        self.states[mst.state_hash(state)] = {"u": user_id, "kind": kind, "verifier": verifier, "features": features,
                                              "account_id": account_id, "sealed": dict(sealed or {}), "interval_s": interval_s,
                                              "next": self.clock + interval_s}
        return True

    def take_state(self, user_id, state):
        h = mst.state_hash(state)
        v = self.states.get(h)
        if not v or v["u"] != user_id or v["kind"] != "code":
            return None
        del self.states[h]
        return {k: v[k] for k in ("verifier", "features", "account_id")}

    def get_flow(self, user_id, flow):
        v = self.states.get(mst.state_hash(flow))
        if not v or v["u"] != user_id or v["kind"] != "device":
            return None
        return {"sealed": dict(v["sealed"]), "features": v["features"], "account_id": v["account_id"],
                "interval_s": v["interval_s"], "wait_s": max(0.0, v["next"] - self.clock)}

    def schedule_poll(self, user_id, flow, interval_s):
        v = self.states[mst.state_hash(flow)]
        v.update(interval_s=interval_s, next=self.clock + interval_s)

    def end_flow(self, user_id, flow):
        self.states.pop(mst.state_hash(flow), None)

    def accounts_of(self, user_id):
        return [dict(a) for a in self.accs.values() if a["user_id"] == user_id]

    def account(self, user_id, account_id):
        a = self.accs.get(account_id)
        return dict(a) if a and a["user_id"] == user_id else None

    def account_by_sub(self, user_id, sub):
        return next((dict(a) for a in self.accs.values() if a["user_id"] == user_id and a["sub"] == sub), None)

    def mail_accounts(self):
        return [dict(a) for a in self.accs.values() if "mail_imap" in mapi.features_in(a["scopes"])]

    def upsert_account(self, user_id, account_id, sub, sealed, scopes):
        self.accs[account_id] = {"id": account_id, "user_id": user_id, "sub": sub, "secrets": dict(sealed), "scopes": scopes,
                                 "needs_reauth": False, "reauth_reason": ""}

    def update_secrets(self, user_id, account_id, sealed):
        self.accs[account_id]["secrets"] = dict(sealed)

    def set_reauth(self, user_id, account_id, reason):
        self.accs[account_id].update(needs_reauth=True, reauth_reason=reason)
        return True

    def delete_account(self, user_id, account_id):
        self.accs.pop(account_id, None)


@pytest.fixture
def world(monkeypatch, tmp_path):
    keyfile = tmp_path / "connector.key"
    keyfile.write_text(KEY + "\n")
    keyfile.chmod(0o600)
    secret_file = tmp_path / "ms-secret"
    secret_file.write_text(SECRET + "\n")
    monkeypatch.setenv("CONNECTOR_KEY_FILE", str(keyfile))
    monkeypatch.setenv("MICROSOFT_MAIL_ENABLED", "1")
    monkeypatch.setenv("MICROSOFT_MAIL_OAUTH_CLIENT_ID", CID)
    monkeypatch.setenv("MICROSOFT_MAIL_OAUTH_CLIENT_SECRET_FILE", str(secret_file))
    monkeypatch.delenv("MICROSOFT_MAIL_OAUTH_TENANT", raising=False)
    monkeypatch.setenv("WEB_PUBLIC_URL", "https://eri.example.test")
    ms = FakeMicrosoft()
    monkeypatch.setattr(mapi, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(ms.handler)))
    mapi._ACCESS.clear()
    m = MemStore()
    for name in ("put_state", "take_state", "get_flow", "schedule_poll", "end_flow", "accounts_of", "account",
                 "account_by_sub", "mail_accounts", "upsert_account", "update_secrets", "set_reauth", "delete_account"):
        monkeypatch.setattr(mst, name, getattr(m, name))
    ms.store = m
    return ms


def connect(client, who="oidc-bob", user="bob", body=None):
    return client.post(f"/v1/users/{user}/microsoft/connect", headers=CALLERS[who], json=body or {})


def finish(client, state, who="oidc-bob", user="bob", code="good", **extra):
    return client.post(f"/v1/users/{user}/microsoft/callback", headers=CALLERS[who], json={"code": code, "state": state, **extra})


def link(client, world, who="oidc-bob", user="bob"):
    r = connect(client, who, user)
    assert r.status_code == 200, r.text
    return finish(client, r.json()["state"], who, user)


def device(client, who="oidc-bob", user="bob", body=None):
    return client.post(f"/v1/users/{user}/microsoft/device/start", headers=CALLERS[who], json=body or {})


def poll(client, flow, who="oidc-bob", user="bob"):
    return client.post(f"/v1/users/{user}/microsoft/device/poll", headers=CALLERS[who], json={"flow": flow})


# ── browser flow ─────────────────────────────────────────────────────────────

def test_authorize_url_has_pkce_state_minimal_scopes_and_exact_redirect(client, world):
    r = connect(client)
    u = urlsplit(r.json()["url"])
    q = parse_qs(u.query)
    assert u.netloc == "login.microsoftonline.com" and u.path == "/common/oauth2/v2.0/authorize"
    assert q["redirect_uri"] == ["https://eri.example.test/"] and q["code_challenge_method"] == ["S256"]
    assert q["state"][0].startswith("ms1.") and q["client_id"] == [CID]
    scopes = q["scope"][0].split()
    assert IMAP in scopes and "offline_access" in scopes and SEND not in scopes          # reading only until sending is asked
    assert not any("Graph" in s or s.startswith("User.") for s in scopes)
    assert SECRET not in r.text


def test_full_flow_seals_tokens_and_returns_none(client, world, caplog):
    caplog.set_level(logging.DEBUG)
    r = connect(client)
    challenge = parse_qs(urlsplit(r.json()["url"]).query)["code_challenge"][0]
    done = finish(client, r.json()["state"])
    assert done.status_code == 200, done.text
    v = world.exchanges[0]["code_verifier"]
    assert base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode() == challenge
    body = done.json()
    assert body["email"] == "bob@outlook.example" and body["features"] == ["mail_imap"] and body["can_send"] is False
    assert body["manage_url"] == mapi.MANAGE_WORK and body["personal"] is False
    acc = world.store.accounts_of("bob")[0]
    assert acc["sub"] == f"{TID}:oid-bob"
    for f, plain in (("refresh_token", RT_BOB), ("email_secret", "bob@outlook.example")):
        assert acc["secrets"][f].startswith("sbenc:v1:") and plain not in acc["secrets"][f]
    with pytest.raises(cc.ConnectorCryptoError):
        cc.open_(acc["secrets"]["refresh_token"], owner="alice", row_key=f"microsoft:{acc['id']}", field_name="refresh_token",
                 ring=cc.load_keyring())
    blob = done.text + r.text + "\n".join(x.getMessage() for x in caplog.records)
    for secret in (RT_BOB, "EwAfake", SECRET, world.exchanges[0]["code"], v):
        assert secret not in blob


def test_personal_account_points_to_the_microsoft_account_page(client, world):
    world.plan.update(tid=mapi.CONSUMERS_TENANT)
    body = link(client, world).json()
    assert body["personal"] is True and body["manage_url"] == mapi.MANAGE_PERSONAL


def test_status_never_returns_tokens(client, world):
    link(client, world)
    r = client.get("/v1/users/bob/microsoft", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200 and r.json()["accounts"][0]["email"] == "bob@outlook.example" and r.json()["code_available"]
    for secret in (RT_BOB, "EwAfake", "sbenc:"):
        assert secret not in r.text


def test_state_replay_other_person_and_forged_state(client, world):
    state = connect(client).json()["state"]
    assert finish(client, state, who="oidc-alice", user="alice").status_code == 403         # not burned by someone else
    assert not world.store.accounts_of("alice")
    assert finish(client, state).status_code == 200
    again = finish(client, state)
    assert again.status_code == 403 and again.headers["X-Error-Code"] == "microsoft.bad_state"
    for st in ("", "x", "ms1.not-issued", "gg1.abc"):
        assert finish(client, st).status_code == 403


def test_only_the_person_in_their_own_session(client, world):
    for who in ("admin-token", "oidc-alice"):
        r = connect(client, who=who, user="bob")
        assert r.status_code == 403 and r.headers["X-Error-Code"] in ("microsoft.web_only", "microsoft.self_only")
    assert client.get("/v1/users/bob/microsoft", headers=bearer(T_SERVICE)).status_code == 403


def test_off_by_default_and_the_device_flow_needs_no_secret(client, world, monkeypatch):
    monkeypatch.delenv("MICROSOFT_MAIL_ENABLED")
    r = connect(client)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "microsoft.unavailable"
    assert device(client).status_code == 409
    monkeypatch.setenv("MICROSOFT_MAIL_ENABLED", "1")
    monkeypatch.delenv("MICROSOFT_MAIL_OAUTH_CLIENT_SECRET_FILE")
    assert connect(client).status_code == 409                                                  # browser flow needs the secret
    assert device(client).status_code == 200                                                   # the code sign-in does not


def test_denied_consent_stores_nothing(client, world):
    state = connect(client).json()["state"]
    r = client.post("/v1/users/bob/microsoft/callback", headers=CALLERS["oidc-bob"], json={"error": "access_denied", "state": state})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "microsoft.denied"
    assert not world.store.accounts_of("bob") and not world.exchanges


def test_work_tenant_needing_an_administrator_says_so_in_words(client, world):
    # (1) Microsoft sends the browser back with the error in the URL
    state = connect(client).json()["state"]
    r = client.post("/v1/users/bob/microsoft/callback", headers=CALLERS["oidc-bob"],
                    json={"error": "access_denied", "state": state,
                          "error_description": "AADSTS65001: The user or administrator has not consented to use the application"})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "microsoft.admin_consent_required"
    assert "administrator" in r.json()["detail"].lower() and "AADSTS" not in r.text
    # (2) the token endpoint says it
    world.error = (400, {"error": "invalid_grant", "error_codes": [90094], "error_description": "AADSTS90094: Admin consent required"})
    r = link(client, world)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "microsoft.admin_consent_required"
    assert not world.store.accounts_of("bob")


@pytest.mark.parametrize("aadsts,code", [(700016, "microsoft.app_not_in_tenant"), (53003, "microsoft.blocked_by_policy"),
                                         (50076, "microsoft.mfa_required"), (7000218, "microsoft.public_client_off"),
                                         (90133, "microsoft.tenant_needed"), (7000215, "microsoft.client_secret_invalid")])
def test_other_tenant_answers_have_their_own_plain_code(client, world, aadsts, code):
    world.error = (400, {"error": "invalid_request", "error_description": f"AADSTS{aadsts}: something"})
    r = link(client, world)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == code and "AADSTS" not in r.text


def test_scope_downgrade_refused(client, world):
    world.plan["scope"] = "openid profile email"                          # the mail permission was not granted
    r = link(client, world)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "microsoft.scope_missing"
    assert not world.store.accounts_of("bob")


def test_no_refresh_token_for_a_new_account_is_refused(client, world):
    world.plan["refresh"] = ""
    r = link(client, world)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "microsoft.no_refresh_token" and not world.store.accounts_of("bob")


def test_identity_must_be_for_our_client_and_tenant(client, world, monkeypatch):
    real = world._ok

    def bad_aud(scope=None):
        r = real(scope)
        d = r.json()
        d["id_token"] = _idtoken(aud="someone-else")
        return httpx.Response(200, json=d)
    monkeypatch.setattr(world, "_ok", bad_aud)
    r = link(client, world)
    assert r.status_code == 502 and r.headers["X-Error-Code"] == "microsoft.bad_identity" and not world.store.accounts_of("bob")

    def bad_iss(scope=None):
        d = real(scope).json()
        d["id_token"] = _idtoken(iss="https://evil.example/" + TID + "/v2.0")
        return httpx.Response(200, json=d)
    monkeypatch.setattr(world, "_ok", bad_iss)
    assert link(client, world).headers["X-Error-Code"] == "microsoft.bad_identity"

    def mismatch(scope=None):
        d = real(scope).json()
        d["id_token"] = _idtoken(iss="https://login.microsoftonline.com/ffffffff-0000-0000-0000-000000000000/v2.0")
        return httpx.Response(200, json=d)
    monkeypatch.setattr(world, "_ok", mismatch)
    assert link(client, world).headers["X-Error-Code"] == "microsoft.bad_identity"


def test_sending_is_a_separate_incremental_consent_on_the_same_account(client, world):
    acc = link(client, world).json()
    assert acc["can_send"] is False
    # without an account the send permission alone is refused; with it, only the send scope is asked
    assert connect(client, body={"features": ["mail_send"]}).status_code == 422
    r = connect(client, body={"features": ["mail_send"], "account_id": acc["id"]})
    q = parse_qs(urlsplit(r.json()["url"]).query)
    assert SEND in q["scope"][0].split() and IMAP not in q["scope"][0].split() and q["login_hint"] == ["bob@outlook.example"]
    world.plan.update(scope=f"{SEND} openid profile email", refresh=RT_BOB2)
    done = finish(client, r.json()["state"]).json()
    assert done["id"] == acc["id"] and done["features"] == ["mail_imap", "mail_send"] and done["can_send"] is True
    assert len(world.store.accounts_of("bob")) == 1
    # signed in as somebody else: refused
    r = connect(client, body={"features": ["mail_send"], "account_id": acc["id"]})
    world.plan.update(oid="oid-other")
    assert finish(client, r.json()["state"]).headers["X-Error-Code"] == "microsoft.wrong_account"


def test_sending_declined_on_the_consent_screen_changes_nothing(client, world):
    acc = link(client, world).json()
    r = connect(client, body={"features": ["mail_send"], "account_id": acc["id"]})
    world.plan.update(scope="openid profile email")
    assert finish(client, r.json()["state"]).headers["X-Error-Code"] == "microsoft.write_not_granted"
    assert world.store.accounts_of("bob")[0]["scopes"] == " ".join(sorted(READ_SCOPE.split()))


# ── device code flow ─────────────────────────────────────────────────────────

def test_device_flow_pending_then_slow_down_then_linked(client, world, caplog):
    caplog.set_level(logging.DEBUG)
    s = device(client)
    assert s.status_code == 200, s.text
    d = s.json()
    assert d["user_code"] == "ABCD1234" and d["verification_uri"] == "https://microsoft.com/devicelogin" and d["flow"].startswith("mf1.")
    assert "DEVICE-CODE-SECRET" not in s.text
    # the device code is sealed at rest, bound to the person
    stored = next(iter(world.store.states.values()))["sealed"]["device_code"]
    assert stored.startswith("sbenc:v1:") and "DEVICE-CODE-SECRET" not in stored
    # too early: answered pending without asking Microsoft
    assert poll(client, d["flow"]).json() == {"status": "pending", "interval": 5} and not world.device_polls
    world.store.clock += 6
    world.device_answers = ["pending", "slow_down", "ok"]
    assert poll(client, d["flow"]).json()["status"] == "pending"
    assert poll(client, d["flow"]).json() == {"status": "pending", "interval": 5} and world.device_polls == ["pending"]       # interval respected
    world.store.clock += 6
    r = poll(client, d["flow"]).json()
    assert r == {"status": "pending", "interval": 10}                                                                          # slow_down: wider
    world.store.clock += 11
    r = poll(client, d["flow"])
    assert r.status_code == 200 and r.json()["status"] == "linked" and r.json()["account"]["email"] == "bob@outlook.example"
    assert world.device_polls == ["pending", "slow_down", "ok"]
    assert not world.store.states                                                                        # the flow is over
    blob = r.text + s.text + "\n".join(x.getMessage() for x in caplog.records)
    for secret in (RT_BOB, "EwAfake", "DEVICE-CODE-SECRET"):
        assert secret not in blob
    assert poll(client, d["flow"]).status_code == 403                                                    # single use


@pytest.mark.parametrize("answer,code,status", [("declined", "microsoft.denied", 409), ("expired", "microsoft.flow_expired", 410)])
def test_device_flow_ends_on_declined_or_expired(client, world, answer, code, status):
    d = device(client).json()
    world.store.clock += 6
    world.device_answers = [answer]
    r = poll(client, d["flow"])
    assert r.status_code == status and r.headers["X-Error-Code"] == code and not world.store.accounts_of("bob")
    assert not world.store.states


def test_device_flow_work_tenant_without_consent_says_so(client, world):
    d = device(client).json()
    world.store.clock += 6
    world.error = (400, {"error": "invalid_grant", "error_codes": [65001], "error_description": "AADSTS65001"})
    r = poll(client, d["flow"])
    assert r.headers["X-Error-Code"] == "microsoft.admin_consent_required"


def test_device_flow_belongs_to_the_person_who_started_it(client, world):
    d = device(client).json()
    world.store.clock += 6
    r = poll(client, d["flow"], who="oidc-alice", user="alice")
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "microsoft.bad_state"
    assert poll(client, "mf1.nope").status_code == 403 and poll(client, "x").status_code == 403


def test_device_start_is_limited(client, world):
    for _ in range(mst.MAX_PENDING_STATES):
        assert device(client).status_code == 200
    r = device(client)
    assert r.status_code == 429 and r.headers["X-Error-Code"] == "microsoft.pending_limit"


def test_tenant_is_taken_from_the_environment(client, world, monkeypatch):
    monkeypatch.setenv("MICROSOFT_MAIL_OAUTH_TENANT", "consumers")
    assert device(client).status_code == 200                              # the fake asserts the URL carries /consumers/
    monkeypatch.setenv("MICROSOFT_MAIL_OAUTH_TENANT", "../evil")
    assert mapi.tenant() == "common"


# ── internal token route, refresh, rotation, disconnect ──────────────────────

def token(client, acc_id, use="imap", user="bob"):
    return client.post(f"/v1/internal/microsoft/mail/{user}/{acc_id}/token", headers=bearer(T_SERVICE), json={"use": use})


def test_internal_accounts_and_narrow_token(client, world):
    acc = link(client, world).json()
    r = client.get("/v1/internal/microsoft/mail/accounts", headers=bearer(T_SERVICE))
    assert r.json() == {"users": {"bob": [{"id": acc["id"], "email": "bob@outlook.example", "needs_reauth": False, "can": []}]}}
    t = token(client, acc["id"])
    assert t.status_code == 200 and t.headers["Cache-Control"] == "no-store" and t.json()["access_token"] == "EwAfake.fresh"
    assert world.refreshes[0]["scope"] == IMAP and world.refreshes[0]["refresh_token"] == RT_BOB
    assert world.refreshes[0]["client_secret"] == SECRET
    assert token(client, acc["id"]).status_code == 200 and len(world.refreshes) == 1             # cached in memory
    assert token(client, acc["id"], use="send").status_code == 403                                 # not granted
    assert token(client, acc["id"], use="x").status_code == 422
    assert token(client, acc["id"], user="alice").status_code == 403                               # somebody else's account
    assert client.post(f"/v1/internal/microsoft/mail/bob/{acc['id']}/token", headers=CALLERS["oidc-bob"], json={}).status_code in (401, 403)


def test_send_token_only_after_the_send_consent(client, world):
    acc = link(client, world).json()
    r = connect(client, body={"features": ["mail_send"], "account_id": acc["id"]})
    world.plan.update(scope=f"{SEND} openid profile email", refresh=RT_BOB2)
    finish(client, r.json()["state"])
    assert token(client, acc["id"], use="send").status_code == 200
    assert world.refreshes[-1]["scope"] == SEND and world.refreshes[-1]["refresh_token"] == RT_BOB2
    listed = client.get("/v1/internal/microsoft/mail/accounts", headers=bearer(T_SERVICE)).json()["users"]["bob"][0]
    assert listed["can"] == ["send"]


def test_rotated_refresh_token_is_kept(client, world):
    acc = link(client, world).json()
    world.rotate = RT_BOB2
    assert token(client, acc["id"]).status_code == 200
    stored = world.store.accounts_of("bob")[0]
    assert cc.open_(stored["secrets"]["refresh_token"], owner="bob", row_key=f"microsoft:{acc['id']}",
                    field_name="refresh_token", ring=cc.load_keyring()) == RT_BOB2
    assert cc.open_(stored["secrets"]["email_secret"], owner="bob", row_key=f"microsoft:{acc['id']}",
                    field_name="email_secret", ring=cc.load_keyring()) == "bob@outlook.example"


def test_refused_refresh_flags_the_account_for_reconnecting(client, world):
    acc = link(client, world).json()
    world.error = (400, {"error": "invalid_grant", "error_codes": [700082], "error_description": "AADSTS700082: expired"})
    r = token(client, acc["id"])
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "microsoft.needs_reauth"
    assert world.store.accounts_of("bob")[0]["needs_reauth"] is True
    assert token(client, acc["id"]).status_code == 409                                              # no more asks until reconnected
    view = client.get("/v1/users/bob/microsoft", headers=CALLERS["oidc-bob"]).json()["accounts"][0]
    assert view["needs_reauth"] is True
    world.error = None
    assert link(client, world).status_code == 200 and world.store.accounts_of("bob")[0]["needs_reauth"] is False   # reconnect clears it


def test_throttled_refresh_answers_429_with_retry_after(client, world):
    acc = link(client, world).json()
    world.error = (429, {"error": "temporarily_unavailable"})
    r = token(client, acc["id"])
    assert r.status_code == 429 and r.headers["Retry-After"] == "30"


def test_disconnect_deletes_everything_and_says_where_to_revoke(client, world):
    acc = link(client, world).json()
    token(client, acc["id"])
    r = client.delete(f"/v1/users/bob/microsoft/accounts/{acc['id']}", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200 and r.json() == {"status": "deleted", "revoked": False, "manage_url": mapi.MANAGE_WORK}
    assert not world.store.accounts_of("bob") and not mapi._ACCESS
    assert token(client, acc["id"]).status_code == 403
    assert client.delete(f"/v1/users/bob/microsoft/accounts/{acc['id']}", headers=CALLERS["oidc-bob"]).status_code == 404


def test_disconnect_of_somebody_elses_account_is_not_found(client, world):
    world.plan.update(oid="oid-alice", email="alice@outlook.example")
    acc = link(client, world, who="oidc-alice", user="alice").json()
    r = client.delete(f"/v1/users/bob/microsoft/accounts/{acc['id']}", headers=CALLERS["oidc-bob"])
    assert r.status_code == 404 and world.store.accounts_of("alice")


def test_setup_is_for_administrators_and_has_no_secret(client, world):
    r = client.get("/v1/microsoft/setup", headers=CALLERS["admin-token"])
    assert r.status_code == 200 and r.json()["redirect_uri"] == "https://eri.example.test/" and r.json()["code_available"]
    assert SECRET not in r.text and CID not in r.text
    assert client.get("/v1/microsoft/setup", headers=CALLERS["oidc-bob"]).status_code == 403


def test_the_mail_scopes_are_exactly_the_minimal_ones():
    assert mapi.FEATURES == {"mail_imap": (IMAP,), "mail_send": (SEND,)}
    assert set(mapi.BASE_SCOPES) == {"openid", "email", "profile", "offline_access"}
    assert mapi.features_in("IMAP.AccessAsUser.All openid") == ["mail_imap"]                       # either spelling of the scope
