# SPDX-License-Identifier: MPL-2.0
"""«Connect Google»: OAuth web flow against a FAKE Google (httpx MockTransport), token
sealing, per-person isolation, scope downgrade, replay, no secret in logs.

The SQL layer is replaced by an in-memory double with the same function signatures
(`google_store`); the real SQL runs in `pg_google_check.py` against a scratch Postgres.
"""
import base64
import hashlib
import json
import logging
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from conftest import CALLERS, FAKE_DB, REGISTRY, T_SERVICE, bearer, srv

from brain_core import connector_crypto as cc
from brain_api import google_api as gapi
from brain_api import google_connect as gc
from brain_api import google_store as gst

KEY = "k1:" + base64.urlsafe_b64encode(b"\x07" * 32).decode()
CID = "client-123.apps.googleusercontent.com"
SECRET = "GOCSPX-super-secret-client"
RT_BOB = "1//refresh-token-of-bob-AAAA"
RT_ALICE = "1//refresh-token-of-alice-BBBB"
CAL = "https://www.googleapis.com/auth/calendar.readonly"
FULL = "https://www.googleapis.com/auth/calendar"
ALL_SCOPES = f"openid https://www.googleapis.com/auth/userinfo.email {CAL}"
FULL_SCOPES = f"{ALL_SCOPES} {FULL}"


def _idtoken(sub, email, aud=CID):
    body = base64.urlsafe_b64encode(json.dumps(
        {"iss": "https://accounts.google.com", "aud": aud, "sub": sub, "email": email}).encode()).rstrip(b"=")
    return "h." + body.decode() + ".s"


class FakeGoogle:
    """What Google would answer. `plan` says what the next code exchange returns."""

    def __init__(self):
        self.revoked, self.exchanges, self.requests = [], [], []
        self.plan = {"sub": "sub-bob", "email": "bob@gmail.example", "refresh": RT_BOB, "scope": ALL_SCOPES}
        self.calendars = [{"id": "bob@gmail.example", "summary": "bob@gmail.example", "accessRole": "owner",
                           "primary": True},
                          {"id": "holidays-cal-id", "summary": "Holidays", "accessRole": "reader"}]
        self.refresh_error = None
        self.drive_files = {"FoLdEr1234567890abc": {"id": "FoLdEr1234567890abc", "name": "Acme Contracts",
                                                    "mimeType": "application/vnd.google-apps.folder"},
                            "FiLe1234567890abcde": {"id": "FiLe1234567890abcde", "name": "notes.txt",
                                                    "mimeType": "text/plain"}}
        self.drive_queries = []
        self.token_sub, self.revoked_subs = {}, set()      # Google revokes a whole grant, not one token

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        url = str(req.url)
        if url.startswith(gapi.TOKEN_URL):
            f = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
            assert f["client_id"] == CID and f["client_secret"] == SECRET
            if f["grant_type"] == "authorization_code":
                self.exchanges.append(f)
                p = self.plan
                for t in (p["refresh"], "ya29.access"):
                    if t:
                        self.token_sub[t] = p["sub"]
                if f["code"] == "bad":
                    return httpx.Response(400, json={"error": "invalid_grant"})
                d = {"access_token": "ya29.access", "expires_in": 3599, "scope": p["scope"],
                     "id_token": _idtoken(p["sub"], p["email"])}
                if p["refresh"]:
                    d["refresh_token"] = p["refresh"]
                return httpx.Response(200, json=d)
            if self.refresh_error or self.token_sub.get(f.get("refresh_token", "")) in self.revoked_subs:
                return httpx.Response(400, json={"error": self.refresh_error or "invalid_grant"})
            return httpx.Response(200, json={"access_token": "ya29.fresh", "expires_in": 3599})
        if url.startswith(gapi.REVOKE_URL):
            assert "?" not in url, "revoke must not carry the token in the URL"
            tok = parse_qs(req.content.decode())["token"][0]
            self.revoked.append(tok)
            self.revoked_subs.add(self.token_sub.get(tok))
            return httpx.Response(200, json={})
        if url.startswith(gapi.API_BASE + "/users/me/calendarList"):
            assert req.headers["Authorization"].startswith("Bearer ya29.")
            return httpx.Response(200, json={"items": self.calendars})
        if url.startswith("https://www.googleapis.com/drive/v3/files"):
            assert req.headers["Authorization"].startswith("Bearer ya29.") and req.method == "GET"
            path = req.url.path.rsplit("/files", 1)[1].strip("/")
            if path:
                f = self.drive_files.get(path)
                return httpx.Response(200, json=f) if f else httpx.Response(404, json={})
            self.drive_queries.append(req.url.params.get("q", ""))
            return httpx.Response(200, json={"files": [{"id": i, "name": f["name"]} for i, f in self.drive_files.items()
                                                       if f["mimeType"] == "application/vnd.google-apps.folder"]})
        return httpx.Response(404)


class MemStore:
    """In-memory twin of google_store, same signatures."""

    def __init__(self):
        self.states, self.accs, self.feats, self.cals = {}, {}, {}, {}
        self.mirrors_removing = []
        self.fscopes, self.conflicts, self.drive = {}, {}, {}

    def sub_in_use(self, sub, except_account_id=""):
        return any(a["sub"] == sub and a["id"] != except_account_id for a in self.accs.values())

    def put_state(self, user_id, state, verifier, features, account_id):
        if sum(1 for v in self.states.values() if v["u"] == user_id) >= gst.MAX_PENDING_STATES:
            return False
        self.states[gst.state_hash(state)] = {"u": user_id, "verifier": verifier, "features": features,
                                              "account_id": account_id}
        return True

    def take_state(self, user_id, state):
        h = gst.state_hash(state)
        v = self.states.get(h)
        if not v or v["u"] != user_id:
            return None
        del self.states[h]
        return {k: v[k] for k in ("verifier", "features", "account_id")}

    def accounts_of(self, user_id):
        return [dict(a) for a in self.accs.values() if a["user_id"] == user_id]

    def account(self, user_id, account_id):
        a = self.accs.get(account_id)
        return dict(a) if a and a["user_id"] == user_id else None

    def account_by_sub(self, user_id, sub):
        return next((dict(a) for a in self.accs.values() if a["user_id"] == user_id and a["sub"] == sub), None)

    def upsert_account(self, user_id, account_id, sub, sealed, scopes, features, feature_scopes=None):
        self.accs[account_id] = {"id": account_id, "user_id": user_id, "sub": sub, "secrets": dict(sealed),
                                 "scopes": scopes, "needs_reauth": False, "reauth_reason": "",
                                 "reauth_notified": False}
        self.feats.setdefault(account_id, set()).update(features)
        for f in features:
            self.fscopes.setdefault(account_id, {})[f] = (feature_scopes or {}).get(f, "")

    def feature_scopes(self, account_id):
        return {f: s for f, s in self.fscopes.get(account_id, {}).items() if f in self.feats.get(account_id, ())}

    def set_feature_scopes(self, account_id, granted, only=None):
        for f in self.feature_scopes(account_id):
            if only is None or f in only:
                self.fscopes[account_id][f] = granted

    def disable_twoway(self, user_id, account_id):
        self.feats.get(account_id, set()).discard("calendar_twoway")
        for (a, _), c in self.cals.items():
            if a == account_id and c["user_id"] == user_id and c["sync_mode"] == "twoway":
                c.update(dry_run=True, approve_once=False, last_plan={}, review_state="")
        return True

    def conflict_counts(self, user_id, account_id):
        return {g: len(v) for (a, g), v in self.conflicts.items() if a == account_id}

    def conflicts_of(self, user_id, account_id, gcal_id, limit=50):
        return list(self.conflicts.get((account_id, gcal_id), []))[:limit]

    def pair_mode(self, user_id, account_id, gcal_id, mode):
        c = self.cals.get((account_id, gcal_id))
        if not c or c["user_id"] != user_id:
            return False
        if mode == "twoway":
            if c["sync_mode"] != "twoway":
                c.update(sync_mode="twoway", dry_run=True, review_state="", last_plan={})
            elif not c["write_enabled"]:                        # writing back on: behind a new preview
                c.update(dry_run=True, last_plan={})
            c["write_enabled"] = True
        else:
            c["write_enabled"] = False
        return True

    def apply_pair(self, user_id, account_id, gcal_id):
        c = self.cals.get((account_id, gcal_id))
        if not c or c["user_id"] != user_id or c["sync_mode"] != "twoway" or not c["write_enabled"]:
            return False
        c.update(dry_run=False, approve_once=True)
        return True

    def features_of(self, account_id):
        return sorted(self.feats.get(account_id, ()))

    def disable_feature(self, user_id, account_id, feature):
        if self.accs.get(account_id, {}).get("user_id") != user_id or feature not in self.feats.get(account_id, ()):
            return False
        self.feats[account_id].discard(feature)
        return True

    def mail_accounts(self):
        return [dict(a) for i, a in self.accs.items() if "gmail_readonly" in self.feats.get(i, ())]

    def drive_accounts(self):
        return [dict(a) for i, a in self.accs.items() if "drive_readonly" in self.feats.get(i, ())]

    def drive_folders(self, user_id, account_id=""):
        return [dict(f) for (a, _), f in self.drive.items()
                if f["user_id"] == user_id and (not account_id or a == account_id)]

    def drive_all_folders(self):
        return [dict(f) for f in self.drive.values()]

    def drive_add_folder(self, user_id, account_id, folder_id, name, project):
        if self.accs.get(account_id, {}).get("user_id") != user_id:
            return None
        row = self.drive.setdefault((account_id, folder_id), {
            "account_id": account_id, "folder_id": folder_id, "user_id": user_id, "created": "", "last_sync": "",
            "state": "", "error": "", "files": 0, "indexed": 0})
        row.update(name=name, project=project)
        return dict(row)

    def drive_remove_folder(self, user_id, account_id, folder_id):
        f = self.drive.get((account_id, folder_id))
        if not f or f["user_id"] != user_id:
            return False
        del self.drive[(account_id, folder_id)]
        return True

    def drive_set_status(self, account_id, folder_id, state, error, files, indexed):
        f = self.drive.get((account_id, folder_id))
        if not f:
            return False
        f.update(state=state, error=error, files=files, indexed=indexed, last_sync="2026-12-10T00:00:00+00:00")
        return True

    def set_reauth(self, user_id, account_id, reason):
        self.accs[account_id].update(needs_reauth=True, reauth_reason=reason)
        return True

    def calendars_of(self, user_id, account_id):
        return [dict(c) for (a, _), c in self.cals.items() if a == account_id and c["user_id"] == user_id]

    def merge_calendars(self, user_id, account_id, items):
        for it in items:
            k = (account_id, it["id"])
            if k in self.cals:
                self.cals[k].update(summary=it["summary"])
            else:
                self.cals[k] = {"user_id": user_id, "id": it["id"], "summary": it["summary"],
                                "access_role": it["access_role"], "primary": it["primary"],
                                "selected": it["primary"], "nc_name": it["summary"], "mirrored": False,
                                "last_sync": None, "next_sync": None, "last_error": "", "event_count": 0,
                                "sync_requested": False, "removing": False, "sync_mode": "readonly",
                                "write_enabled": False, "dry_run": True, "review_state": "", "last_plan": {},
                                "last_stats": {}}

    def select_calendar(self, user_id, account_id, gcal_id, selected, nc_name):
        c = self.cals.get((account_id, gcal_id))
        if not c or c["user_id"] != user_id:
            return False
        c["selected"] = selected
        if nc_name is not None:
            c["nc_name"] = nc_name
        return True

    def request_sync(self, user_id, account_id):
        n = 0
        for (a, _), c in self.cals.items():
            if a == account_id and c["user_id"] == user_id and c["selected"]:
                c["sync_requested"] = True
                n += 1
        return n

    def delete_account(self, user_id, account_id, keep_mirrors):
        self.accs.pop(account_id, None)
        self.feats.pop(account_id, None)
        for k in [k for k in self.drive if k[0] == account_id]:
            del self.drive[k]
        for k in [k for k, c in self.cals.items() if k[0] == account_id]:
            if keep_mirrors:
                del self.cals[k]
            else:
                self.cals[k]["removing"] = True
                self.mirrors_removing.append(k)


@pytest.fixture
def world(monkeypatch, tmp_path):
    keyfile = tmp_path / "connector.key"
    keyfile.write_text(KEY + "\n")
    keyfile.chmod(0o600)
    monkeypatch.setenv("CONNECTOR_KEY_FILE", str(keyfile))
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", CID)
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", SECRET)
    monkeypatch.setenv("WEB_PUBLIC_URL", "https://eri.example.test")
    g = FakeGoogle()
    monkeypatch.setattr(gapi, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(g.handler)))
    gapi._ACCESS.clear()
    m = MemStore()
    for name in ("put_state", "take_state", "accounts_of", "account", "account_by_sub", "upsert_account",
                 "features_of", "set_reauth", "calendars_of", "merge_calendars", "select_calendar",
                 "request_sync", "delete_account", "sub_in_use", "feature_scopes", "set_feature_scopes",
                 "disable_twoway", "conflict_counts", "conflicts_of", "pair_mode", "apply_pair", "disable_feature",
                 "mail_accounts", "drive_accounts", "drive_folders", "drive_all_folders", "drive_add_folder",
                 "drive_remove_folder", "drive_set_status"):
        monkeypatch.setattr(gst, name, getattr(m, name))
    g.store = m
    return g


def connect(client, who="oidc-bob", user="bob", body=None):
    r = client.post(f"/v1/users/{user}/google/connect", headers=CALLERS[who], json=body or {})
    return r


def finish(client, state, who="oidc-bob", user="bob", code="good", **extra):
    return client.post(f"/v1/users/{user}/google/callback", headers=CALLERS[who],
                       json={"code": code, "state": state, **extra})


def link(client, world, who="oidc-bob", user="bob"):
    r = connect(client, who, user)
    assert r.status_code == 200, r.text
    return finish(client, r.json()["state"], who, user)


def test_authorize_url_has_pkce_state_offline_and_exact_redirect(client, world):
    r = connect(client)
    q = parse_qs(urlsplit(r.json()["url"]).query)
    assert urlsplit(r.json()["url"]).netloc == "accounts.google.com"
    assert q["redirect_uri"] == ["https://eri.example.test/"]
    assert q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"]
    assert q["prompt"] == ["consent"] and q["include_granted_scopes"] == ["true"]
    assert q["state"][0].startswith("gg1.") and CAL in q["scope"][0].split()
    assert SECRET not in r.text


def test_full_flow_seals_tokens_and_returns_none(client, world, caplog):
    caplog.set_level(logging.DEBUG)
    r = connect(client)
    state = r.json()["state"]
    # PKCE: the verifier we send at exchange matches the challenge in the URL
    challenge = parse_qs(urlsplit(r.json()["url"]).query)["code_challenge"][0]
    done = finish(client, state)
    assert done.status_code == 200, done.text
    v = world.exchanges[0]["code_verifier"]
    assert base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode() == challenge
    body = done.json()
    assert body["email"] == "bob@gmail.example" and body["features"] == ["calendar_mirror"]
    assert [c["id"] for c in body["calendars"] if c["selected"]] == ["bob@gmail.example"]   # primary only
    # at rest: sealed, bound to (person, row, field)
    acc = world.store.accounts_of("bob")[0]
    for f, plain in (("refresh_token", RT_BOB), ("email_secret", "bob@gmail.example")):
        assert acc["secrets"][f].startswith("sbenc:v1:") and plain not in acc["secrets"][f]
    ring = cc.load_keyring()
    with pytest.raises(cc.ConnectorCryptoError):
        cc.open_(acc["secrets"]["refresh_token"], owner="alice", row_key=f"google:{acc['id']}",
                 field_name="refresh_token", ring=ring)
    # nothing secret in responses or logs
    blob = done.text + r.text + "\n".join(x.getMessage() for x in caplog.records)
    for secret in (RT_BOB, "ya29.access", SECRET, world.exchanges[0]["code"], v):
        assert secret not in blob


def test_status_never_returns_tokens(client, world):
    link(client, world)
    r = client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200 and r.json()["accounts"][0]["email"] == "bob@gmail.example"
    for secret in (RT_BOB, "ya29", "sbenc:"):
        assert secret not in r.text


def test_state_replay_is_refused(client, world):
    state = connect(client).json()["state"]
    assert finish(client, state).status_code == 200
    again = finish(client, state)
    assert again.status_code == 403 and again.headers["X-Error-Code"] == "google.bad_state"


def test_state_of_another_person_is_refused_and_not_burned(client, world):
    state = connect(client).json()["state"]                       # bob starts
    # alice (an administrator, signed in) presents bob's state on her own URL
    r = finish(client, state, who="oidc-alice", user="alice")
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "google.bad_state"
    assert not world.store.accounts_of("alice")
    assert finish(client, state).status_code == 200               # still bob's


def test_forged_and_missing_state(client, world):
    for st in ("", "x", "gg1.not-issued", "gh1.abc"):
        assert finish(client, st).status_code == 403


def test_denied_consent_stores_nothing(client, world):
    state = connect(client).json()["state"]
    r = client.post("/v1/users/bob/google/callback", headers=CALLERS["oidc-bob"],
                    json={"error": "access_denied", "state": state})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.denied"
    assert not world.store.accounts_of("bob") and not world.exchanges


def test_scope_downgrade_refused_and_grant_revoked(client, world):
    world.plan["scope"] = "openid https://www.googleapis.com/auth/userinfo.email"      # calendar unticked
    r = link(client, world)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.scope_missing"
    assert not world.store.accounts_of("bob") and world.revoked == [RT_BOB]


def test_no_refresh_token_for_new_account_is_refused(client, world):
    world.plan["refresh"] = ""
    r = link(client, world)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.no_refresh_token"
    assert not world.store.accounts_of("bob") and world.revoked == ["ya29.access"]


def test_reconsent_keeps_one_row_and_old_token_if_no_new_one(client, world):
    link(client, world)
    world.plan["refresh"] = ""                                    # Google sends none on re-consent
    r = link(client, world)
    assert r.status_code == 200 and len(world.store.accounts_of("bob")) == 1
    acc = world.store.accounts_of("bob")[0]
    assert cc.open_(acc["secrets"]["refresh_token"], owner="bob", row_key=f"google:{acc['id']}",
                    field_name="refresh_token", ring=cc.load_keyring()) == RT_BOB


def test_two_google_accounts_per_person(client, world):
    link(client, world)
    world.plan.update(sub="sub-bob-2", email="bob.work@corp.example", refresh="1//second")
    assert link(client, world).status_code == 200
    emails = {a["email"] for a in client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()["accounts"]}
    assert emails == {"bob@gmail.example", "bob.work@corp.example"}


def test_incremental_auth_on_wrong_google_account_is_refused(client, world):
    first = link(client, world).json()["id"]
    world.plan.update(sub="sub-other", email="other@x.example", refresh="1//o")
    r = connect(client, body={"account_id": first})
    done = finish(client, r.json()["state"])
    assert done.status_code == 409 and done.headers["X-Error-Code"] == "google.wrong_account"
    assert "1//o" in world.revoked


def test_wrong_audience_id_token_refused(client, world, monkeypatch):
    monkeypatch.setattr(gapi, "_id_claims", lambda t: {"iss": "https://accounts.google.com", "aud": "someone-else",
                                                        "sub": "x"})
    r = link(client, world)
    assert r.status_code == 502 and not world.store.accounts_of("bob")


def test_google_error_on_exchange_is_plain(client, world):
    state = connect(client).json()["state"]
    r = finish(client, state, code="bad")
    assert r.status_code == 409 and "invalid_grant" not in r.text


# ── who may do what ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("who", ["service-all", "personal-all", "admin-token", "bob-token", "alice-token",
                                 "no-token", "empty-scope", "oidc-unknown"])
def test_only_the_signed_in_person_can_use_the_routes(client, world, who):
    for method, path in (("GET", "/v1/users/bob/google"), ("POST", "/v1/users/bob/google/connect"),
                         ("POST", "/v1/users/bob/google/callback"),
                         ("DELETE", "/v1/users/bob/google/accounts/g1")):
        r = client.request(method, path, headers=CALLERS[who], json={} if method == "POST" else None)
        assert r.status_code in (401, 403), (who, method, path, r.status_code)


def test_admin_oidc_cannot_touch_somebody_elses_accounts(client, world):
    link(client, world)
    acc = world.store.accounts_of("bob")[0]["id"]
    for method, path in (("GET", "/v1/users/bob/google"), ("POST", "/v1/users/bob/google/connect"),
                         ("DELETE", f"/v1/users/bob/google/accounts/{acc}"),
                         ("POST", f"/v1/users/bob/google/accounts/{acc}/sync"),
                         ("PUT", f"/v1/users/bob/google/accounts/{acc}/calendars")):
        r = client.request(method, path, headers=CALLERS["oidc-alice"], json={})
        assert r.status_code == 403 and r.headers["X-Error-Code"] == "google.self_only", (method, path)
    assert world.store.accounts_of("bob") and not world.revoked


def test_account_id_of_another_person_is_not_found(client, world):
    link(client, world)                                            # bob's account
    bobs = world.store.accounts_of("bob")[0]["id"]
    for method, path in (("DELETE", f"/v1/users/alice/google/accounts/{bobs}"),
                         ("POST", f"/v1/users/alice/google/accounts/{bobs}/sync"),
                         ("POST", f"/v1/users/alice/google/accounts/{bobs}/calendars/refresh"),
                         ("PUT", f"/v1/users/alice/google/accounts/{bobs}/calendars")):
        r = client.request(method, path, headers=CALLERS["oidc-alice"], json={"calendars": []})
        assert r.status_code == 404, (method, path)
    assert world.store.accounts_of("bob") and not world.revoked


def test_admin_setup_is_admin_only_and_secret_free(client, world):
    assert client.get("/v1/google/setup", headers=CALLERS["oidc-bob"]).status_code == 403
    r = client.get("/v1/google/setup", headers=CALLERS["oidc-alice"])
    assert r.status_code == 200 and r.json()["redirect_uri"] == "https://eri.example.test/"
    assert SECRET not in r.text and CID not in r.text and r.json()["available"] is True


def test_refuses_without_connector_key(client, world, monkeypatch):
    monkeypatch.delenv("CONNECTOR_KEY_FILE")
    monkeypatch.delenv("CONNECTOR_KEY", raising=False)
    r = connect(client)
    assert r.status_code == 503 and r.headers["X-Error-Code"] == "google.key_required"


def test_unavailable_without_client_config(client, world, monkeypatch):
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID")
    r = connect(client)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.unavailable"
    assert client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()["available"] is False


@pytest.mark.parametrize("url", ["", "http://eri.example.test", "https://eri.example.test/app", "https://u@eri.example.test"])
def test_redirect_uri_strict(url, monkeypatch):
    monkeypatch.setenv("WEB_PUBLIC_URL", url)
    with pytest.raises(gapi.GoogleError):
        gapi.redirect_uri()


# ── calendars, sync request, disconnect ──────────────────────────────────────

def test_choose_calendars_and_name(client, world):
    acc = link(client, world).json()["id"]
    r = client.put(f"/v1/users/bob/google/accounts/{acc}/calendars", headers=CALLERS["oidc-bob"], json={
        "calendars": [{"id": "holidays-cal-id", "selected": True, "name": "Feste <b>"}]})
    assert r.status_code == 200
    h = next(c for c in r.json()["calendars"] if c["id"].startswith("holidays"))
    assert h["selected"] and h["name"] == "Google – Feste b"
    bad = client.put(f"/v1/users/bob/google/accounts/{acc}/calendars", headers=CALLERS["oidc-bob"],
                     json={"calendars": [{"id": "nope", "selected": True}]})
    assert bad.status_code == 404


def test_mirror_name_always_prefixed():
    assert gc.mirror_name("Work", "x") == "Google – Work"
    assert gc.mirror_name("Google – Work", "x") == "Google – Work"
    assert gc.mirror_name("", "Fallback") == "Google – Fallback"
    assert gc.mirror_name("../../etc", "x") == "Google – ....etc"


def test_disconnect_revokes_in_post_body_and_keeps_or_removes_mirrors(client, world):
    acc = link(client, world).json()["id"]
    r = client.delete(f"/v1/users/bob/google/accounts/{acc}?mirrors=remove", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200 and r.json()["revoked"] is True
    assert world.revoked == [RT_BOB]
    assert not world.store.accounts_of("bob") and world.store.mirrors_removing
    acc = link(client, world).json()["id"]
    client.delete(f"/v1/users/bob/google/accounts/{acc}", headers=CALLERS["oidc-bob"])
    assert not world.store.calendars_of("bob", acc)


def test_sync_now_queues_selected_only(client, world):
    acc = link(client, world).json()["id"]
    r = client.post(f"/v1/users/bob/google/accounts/{acc}/sync", headers=CALLERS["oidc-bob"])
    assert r.json() == {"queued": 1}


def test_revoked_refresh_token_marks_needs_reauth(client, world):
    acc = link(client, world).json()["id"]
    gapi._ACCESS.clear()
    world.refresh_error = "invalid_grant"
    r = client.post(f"/v1/users/bob/google/accounts/{acc}/calendars/refresh", headers=CALLERS["oidc-bob"])
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.needs_reauth"
    assert client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()["accounts"][0]["needs_reauth"]
    assert client.post(f"/v1/users/bob/google/accounts/{acc}/sync",
                       headers=CALLERS["oidc-bob"]).status_code == 409


# ── generic connector paths must not expose or accept Google rows ────────────

def test_generic_service_routes_know_nothing_about_google(client, world):
    link(client, world)
    r = client.get("/v1/users/bob/services", headers=CALLERS["oidc-bob"])
    assert "google" not in json.dumps(r.json()) and RT_BOB not in r.text
    r = client.get("/v1/internal/connections/google", headers=CALLERS["service-all"])
    assert r.status_code == 404
    # a person's token cannot create a connector row that looks like one
    r = client.patch("/v1/users/bob/services/google", headers=CALLERS["oidc-bob"],
                     json={"config": {"refresh_token": "evil"}})
    assert r.status_code in (403, 404, 422)


# ── Google revokes a whole grant: never kill a connection somebody still uses ─

def _refresh_works(world, acc_id, rt):
    gapi._ACCESS.clear()
    import asyncio
    try:
        asyncio.run(gapi.access_token(acc_id, rt))
        return True
    except gapi.NeedsReauth:
        return False


def test_reconsent_with_new_refresh_token_keeps_working_connection(client, world):
    first = link(client, world).json()["id"]
    world.plan["refresh"] = "1//new-refresh"
    assert link(client, world).status_code == 200
    assert world.revoked == []
    assert _refresh_works(world, first, "1//new-refresh")


def test_reconsent_with_unticked_scope_leaves_existing_connection_working(client, world):
    acc = link(client, world).json()["id"]
    world.plan["scope"] = "openid"
    r = link(client, world)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.scope_missing"
    assert world.revoked == [] and _refresh_works(world, acc, RT_BOB)


def test_two_people_same_google_account_one_disconnects_other_keeps_working(client, world):
    bob_acc = link(client, world).json()["id"]
    world.plan.update(refresh="1//alice-token")                     # same Google account, alice's own grant
    alice_acc = link(client, world, "oidc-alice", "alice").json()["id"]
    r = client.delete(f"/v1/users/bob/google/accounts/{bob_acc}", headers=CALLERS["oidc-bob"])
    assert r.json()["revoked"] is False and world.revoked == []
    assert _refresh_works(world, alice_acc, "1//alice-token")
    r = client.delete(f"/v1/users/alice/google/accounts/{alice_acc}", headers=CALLERS["oidc-alice"])
    assert r.json()["revoked"] is True                                # last holder: really revoke


def test_signed_in_through_the_oidc_port_even_with_admin_token_headers(client, world):
    # the OIDC port may also inject the admin token during a migration (nginx.conf notes)
    h = {**bearer(T_SERVICE), "X-Admin-Token": "test-admin-token", "X-Forwarded-Email": "bob@example.test"}
    r = client.get("/v1/users/bob/google", headers=h)
    assert r.status_code == 200, r.text            # the signed-in identity wins over the admin token


# ── «Allow changes from ERI» (two-way) ───────────────────────────────────────

def _calendars(client):
    return {c["id"]: c for c in client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()["accounts"][0]["calendars"]}


def allow_changes(client, world, scope=FULL_SCOPES):
    acc = link(client, world).json()["id"]
    world.plan["scope"] = scope
    r = connect(client, body={"account_id": acc, "features": ["calendar_twoway"]})
    assert r.status_code == 200, r.text
    return acc, r


def test_a_linked_account_is_read_only_until_the_person_allows_changes(client, world):
    body = link(client, world).json()
    assert body["twoway"] == {"allowed": False, "enabled": False, "granted": False, "global": True}
    assert {c["pair"] for c in body["calendars"]} == {"readonly"}


def test_allowing_changes_asks_for_the_full_scope_on_top_of_the_granted_ones(client, world):
    acc, r = allow_changes(client, world)
    q = parse_qs(urlsplit(r.json()["url"]).query)
    assert FULL in q["scope"][0].split() and q["include_granted_scopes"] == ["true"] and q["prompt"] == ["consent"]
    done = finish(client, r.json()["state"])
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["twoway"]["allowed"] and body["twoway"]["granted"]
    assert sorted(body["features"]) == ["calendar_mirror", "calendar_twoway"]
    assert world.store.feature_scopes(acc)["calendar_twoway"] == FULL_SCOPES          # the granted set is recorded
    assert len(world.store.accounts_of("bob")) == 1


def test_allowing_changes_needs_an_existing_account(client, world):
    r = connect(client, body={"features": ["calendar_twoway"]})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "google.account_required"


def test_unticking_the_write_permission_keeps_the_account_read_only(client, world):
    acc, r = allow_changes(client, world, scope=ALL_SCOPES)                          # consent screen: box not ticked
    done = finish(client, r.json()["state"])
    assert done.status_code == 409 and done.headers["X-Error-Code"] == "google.scope_missing"
    body = client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()["accounts"][0]
    assert body["twoway"]["allowed"] is False and body["features"] == ["calendar_mirror"]
    assert FULL not in world.revoked and world.revoked == []                          # the working connection survives


def test_a_plain_reconnect_refreshes_the_recorded_scope_set(client, world):
    acc, r = allow_changes(client, world)
    finish(client, r.json()["state"])
    world.plan["scope"] = ALL_SCOPES                                                  # person removed the app at Google
    assert link(client, world).status_code == 200
    body = client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()["accounts"][0]
    assert body["twoway"]["enabled"] and body["twoway"]["allowed"] is False           # no stale «full»


def _two_way_ready(client, world):
    acc, r = allow_changes(client, world)
    finish(client, r.json()["state"])
    return acc


def mode(client, acc, gid, m, who="oidc-bob", user="bob"):
    return client.put(f"/v1/users/{user}/google/accounts/{acc}/calendars/{gid}/mode", headers=CALLERS[who], json={"mode": m})


def test_two_way_is_refused_without_the_permission_and_on_read_only_calendars(client, world):
    acc = link(client, world).json()["id"]
    r = mode(client, acc, "bob@gmail.example", "twoway")
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.write_not_allowed"
    acc = _two_way_ready(client, world)
    client.put(f"/v1/users/bob/google/accounts/{acc}/calendars", headers=CALLERS["oidc-bob"],
               json={"calendars": [{"id": "holidays-cal-id", "selected": True}]})
    r = mode(client, acc, "holidays-cal-id", "twoway")
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.calendar_read_only"
    assert mode(client, acc, "nope", "twoway").status_code == 404
    assert mode(client, acc, "bob@gmail.example", "sideways").status_code == 422


def test_two_way_starts_as_a_preview_and_apply_needs_one(client, world):
    acc = _two_way_ready(client, world)
    r = mode(client, acc, "bob@gmail.example", "twoway")
    assert r.status_code == 200
    cal = _calendars(client)["bob@gmail.example"]
    assert cal["pair"] == "preview" and cal["dry_run"] and not cal["can_apply"]
    ap = f"/v1/users/bob/google/accounts/{acc}/calendars/bob@gmail.example/apply"
    r = client.post(ap, headers=CALLERS["oidc-bob"])
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.no_preview"
    world.store.cals[(acc, "bob@gmail.example")]["last_plan"] = {"create_g": 3, "update_g": 2, "delete_g": 0}   # the worker ran
    cal = _calendars(client)["bob@gmail.example"]
    assert cal["can_apply"] and cal["last_plan"]["create_g"] == 3
    assert client.post(ap, headers=CALLERS["oidc-bob"]).status_code == 200
    assert _calendars(client)["bob@gmail.example"]["pair"] == "twoway"


def test_read_only_switch_pauses_writing_and_stopping_changes_drops_every_pair_back_to_a_preview(client, world):
    acc = _two_way_ready(client, world)
    mode(client, acc, "bob@gmail.example", "twoway")
    world.store.cals[(acc, "bob@gmail.example")].update(last_plan={"x": 1}, dry_run=False)
    assert mode(client, acc, "bob@gmail.example", "readonly").status_code == 200
    assert _calendars(client)["bob@gmail.example"]["pair"] == "paused"
    mode(client, acc, "bob@gmail.example", "twoway")
    r = client.delete(f"/v1/users/bob/google/accounts/{acc}/changes", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200 and r.json()["permission_remains_at_google"] is True
    assert r.json()["twoway"]["allowed"] is False and r.json()["features"] == ["calendar_mirror"]
    c = world.store.cals[(acc, "bob@gmail.example")]
    assert c["dry_run"] is True and c["approve_once"] is False and c["sync_mode"] == "twoway"
    assert _calendars(client)["bob@gmail.example"]["pair"] == "paused"


def test_global_write_switch_closes_the_consent_and_the_mode(client, world, monkeypatch):
    acc = _two_way_ready(client, world)
    monkeypatch.setenv("GOOGLE_WRITE", "0")
    r = connect(client, body={"account_id": acc, "features": ["calendar_twoway"]})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.write_disabled"
    assert mode(client, acc, "bob@gmail.example", "twoway").status_code == 409
    body = client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()["accounts"][0]
    assert body["twoway"]["global"] is False
    setup = client.get("/v1/google/setup", headers=CALLERS["oidc-alice"]).json()
    assert setup["write_enabled"] is False and isinstance(setup["counters"], dict) and setup["write_scope"] == FULL


def test_two_way_routes_are_self_only_and_scoped_to_the_person(client, world):
    acc = _two_way_ready(client, world)
    base = f"/v1/users/bob/google/accounts/{acc}"
    for method, path in (("PUT", f"{base}/calendars/bob@gmail.example/mode"), ("DELETE", f"{base}/changes"),
                         ("POST", f"{base}/calendars/bob@gmail.example/apply"),
                         ("GET", f"{base}/calendars/bob@gmail.example/conflicts")):
        r = client.request(method, path, headers=CALLERS["oidc-alice"], json={"mode": "twoway"})
        assert r.status_code == 403 and r.headers["X-Error-Code"] == "google.self_only", (method, path)
    # alice addressing bob's account as her own: not found
    for method, path in (("PUT", f"/v1/users/alice/google/accounts/{acc}/calendars/bob@gmail.example/mode"),
                         ("DELETE", f"/v1/users/alice/google/accounts/{acc}/changes"),
                         ("GET", f"/v1/users/alice/google/accounts/{acc}/calendars/bob@gmail.example/conflicts")):
        r = client.request(method, path, headers=CALLERS["oidc-alice"], json={"mode": "twoway"})
        assert r.status_code == 404, (method, path)
    for who in ("service-all", "admin-token", "bob-token", "no-token"):
        r = client.put(f"{base}/calendars/bob@gmail.example/mode", headers=CALLERS[who], json={"mode": "twoway"})
        assert r.status_code in (401, 403)
    assert world.store.feature_scopes(acc)["calendar_twoway"] and _calendars(client)["bob@gmail.example"]["pair"] == "readonly"


def test_conflict_log_route_returns_kinds_and_ids_only(client, world):
    acc = _two_way_ready(client, world)
    world.store.conflicts[(acc, "bob@gmail.example")] = [{"id": "evt1", "kind": "conflict_google_won", "at": "2026-11-17T10:00:00+00:00"}]
    r = client.get(f"/v1/users/bob/google/accounts/{acc}/calendars/bob@gmail.example/conflicts", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200 and r.json()["conflicts"][0]["kind"] == "conflict_google_won"
    assert _calendars(client)["bob@gmail.example"]["conflicts"] == 1
