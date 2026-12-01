# SPDX-License-Identifier: AGPL-3.0-only
"""Generic bridge provisioning proxy (SPEC §719). The bridge is a fake (`fake.routes`);
every id, handle and credential below is invented. Credentials are sentinels: they must reach
the bridge once and appear nowhere else."""
import json
import logging

import httpx
import pytest

from assist import bridge_provisioning as bp
from conftest import bearer

PROV = "ig-bridge/_matrix/provision/v3"
SECRET = "s3cret-bridge-sentinel"
PASSWORD = "pw-sentinel-Z9"
CODE = "code-sentinel-424242"
COOKIE = {"sessionid": "sessionid-sentinel-A1", "csrftoken": "csrf-sentinel-B2", "mid": "mid-sentinel-C3",
          "ig_did": "didsentinelD4", "ds_user_id": "dsuser-sentinel-E5"}


def _tok(fake, uid="erin", allowed=None, tok="sbmcp_e"):
    fake.add_token(tok, uid, list(allowed or (uid, "family")))
    return bearer(tok)


@pytest.fixture(autouse=True)
def _clean():
    bp.reset_cache()
    bp.reset_flows()
    yield
    bp.reset_cache()
    bp.reset_flows()


@pytest.fixture
def ig(monkeypatch, fake):
    monkeypatch.setenv("MAUTRIX_INSTAGRAM_URL", "http://ig-bridge:29330")
    monkeypatch.setenv("MAUTRIX_INSTAGRAM_SECRET", SECRET)
    monkeypatch.setenv("MATRIX_MONICA_OWNER_MXID", "@erin:example.org")
    monkeypatch.delenv("MAUTRIX_INSTAGRAM_METHODS", raising=False)
    seen = []

    def whoami(logins):
        def h(r):
            seen.append(r)
            return httpx.Response(200, json={"logins": logins})
        fake.routes[f"GET {PROV}/whoami"] = h
    whoami([])
    return whoami, seen


def _login(event, error="", action="", name="alice.invented"):
    st = {"state_event": event}
    if error:
        st["error"] = error
    if action:
        st["user_action"] = action
    return {"id": "login-ig-1", "name": name, "state": st}


def test_requires_auth(client, ig):
    assert client.get("/v1/messaging/bridges").status_code == 401
    assert client.post("/v1/messaging/bridges/instagram/logout", json={"confirm": True}).status_code == 401


def test_every_endpoint_is_owner_only(client, fake, ig):
    h = _tok(fake, uid="cleo", allowed=["cleo", "family"])
    calls = [("GET", "/v1/messaging/bridges"), ("GET", "/v1/messaging/bridges/instagram"),
             ("POST", "/v1/messaging/bridges/instagram/login/start"), ("POST", "/v1/messaging/bridges/instagram/login/step"),
             ("POST", "/v1/messaging/bridges/instagram/login/wait"), ("POST", "/v1/messaging/bridges/instagram/login/cancel"),
             ("POST", "/v1/messaging/bridges/instagram/logout")]
    for m, u in calls:
        r = client.request(m, u, headers=h, json={"confirm": True} if m == "POST" else None)
        assert r.status_code == 403 and r.json()["error"]["code"] == "scope.primary_only", u


@pytest.mark.parametrize("who", ["service", "reader"])
def test_a_service_token_or_a_reader_grant_cannot_manage_bridges(client, fake, ig, who):
    """Control: the owner gets 200 on the listing; an `all` token (primary identity) and a `reader` grant on the owner get 403."""
    assert client.get("/v1/messaging/bridges", headers=_tok(fake, tok="sbmcp_owner")).status_code == 200
    h = _tok(fake, uid="erin", allowed=["all"], tok="sbmcp_svc") if who == "service" \
        else _tok(fake, uid="cleo", allowed=["cleo", "erin"], tok="sbmcp_rd")
    calls = [("GET", "/v1/messaging/bridges"), ("GET", "/v1/messaging/bridges/instagram"),
             ("POST", "/v1/messaging/bridges/instagram/login/start"), ("POST", "/v1/messaging/bridges/instagram/login/step"),
             ("POST", "/v1/messaging/bridges/instagram/login/wait"), ("POST", "/v1/messaging/bridges/instagram/login/cancel"),
             ("POST", "/v1/messaging/bridges/instagram/logout")]
    for m, u in calls:
        r = client.request(m, u, headers=h, json={"confirm": True} if m == "POST" else None)
        assert r.status_code == 403 and r.json()["error"]["code"] == "scope.primary_only", (who, u)


def test_unconfigured_bridge_is_invisible(client, fake, monkeypatch):
    for k in ("MAUTRIX_INSTAGRAM_URL", "MAUTRIX_INSTAGRAM_SECRET", "MAUTRIX_INSTAGRAM_SECRET_FILE", "GMESSAGES_PROVISIONING_URL"):
        monkeypatch.delenv(k, raising=False)
    r = client.get("/v1/messaging/bridges", headers=_tok(fake))
    assert r.status_code == 200 and r.json() == {"bridges": []}
    r = client.post("/v1/messaging/bridges/instagram/login/start", headers=_tok(fake), json={"method": "cookies"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "bridge.not_configured"
    assert client.get("/v1/messaging/bridges/nope", headers=_tok(fake)).status_code == 404


def test_secret_from_file(client, fake, ig, monkeypatch, tmp_path):
    f = tmp_path / "secret"
    f.write_text(SECRET + "\n")
    monkeypatch.delenv("MAUTRIX_INSTAGRAM_SECRET")
    monkeypatch.setenv("MAUTRIX_INSTAGRAM_SECRET_FILE", str(f))
    whoami, seen = ig
    whoami([_login("CONNECTED")])
    assert client.get("/v1/messaging/bridges", headers=_tok(fake)).json()["bridges"][0]["status"] == "connected"
    assert seen[0].headers["authorization"] == f"Bearer {SECRET}"
    assert "%40erin%3Aexample.org" in str(seen[0].url)


def test_status_mapping_and_no_leaks(client, fake, ig):
    whoami, _ = ig
    h = _tok(fake)
    whoami([_login("CONNECTED")])
    b = client.get("/v1/messaging/bridges", headers=h).json()["bridges"][0]
    assert b == {"id": "instagram", "name": "Instagram", "status": "connected", "reason": "", "account": "alice.invented",
                 "login_methods": ["cookies", "password", "android"], "can_logout": True}
    assert SECRET not in json.dumps(b) and "login-ig-1" not in json.dumps(b)
    cases = [([_login("TRANSIENT_DISCONNECT", "ig-ping")], "connected"),
             ([_login("BAD_CREDENTIALS", "ig-checkpoint")], "expired"),
             ([_login("CONNECTED", action="RELOGIN")], "expired"),
             ([_login("CONNECTED"), _login("LOGGED_OUT")], "expired"),
             ([], "not_linked"), ([_login("UNKNOWN_ERROR")], "unknown")]
    for logins, want in cases:
        bp.reset_cache()
        whoami(logins)
        assert client.get("/v1/messaging/bridges/instagram", headers=h).json()["status"] == want, logins
    bp.reset_cache()
    whoami([_login("BAD_CREDENTIALS", "ig-checkpoint")])
    assert client.get("/v1/messaging/bridges/instagram", headers=h).json()["reason"] == "ig-checkpoint"


def test_bridge_down_is_unknown(client, fake, ig):
    fake.routes[f"GET {PROV}/whoami"] = lambda r: httpx.Response(502)
    assert client.get("/v1/messaging/bridges", headers=_tok(fake)).json()["bridges"][0]["status"] == "unknown"


def test_methods_can_be_restricted(client, fake, ig, monkeypatch):
    monkeypatch.setenv("MAUTRIX_INSTAGRAM_METHODS", "cookies, bogus")
    b = client.get("/v1/messaging/bridges", headers=_tok(fake)).json()["bridges"][0]
    assert b["login_methods"] == ["cookies"]
    r = client.post("/v1/messaging/bridges/instagram/login/start", headers=_tok(fake), json={"method": "password"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "login.unknown_method"


def test_google_messages_is_listed_with_its_own_relink(client, fake, ig, monkeypatch):
    from assist import gmessages_bridge
    gmessages_bridge.reset_cache()
    monkeypatch.setenv("GMESSAGES_PROVISIONING_URL", "http://gm-bridge:29336")
    monkeypatch.setenv("GMESSAGES_PROVISIONING_SECRET", "gm-secret-test")
    fake.routes["GET gm-bridge/_matrix/provision/v3/whoami"] = lambda r: httpx.Response(
        200, json={"logins": [{"id": "g1", "name": "x", "state": {"state_event": "BAD_CREDENTIALS"}}]})
    bs = {b["id"]: b for b in client.get("/v1/messaging/bridges", headers=_tok(fake)).json()["bridges"]}
    assert bs["gmessages"]["status"] == "expired" and bs["gmessages"]["login_methods"] == ["relink"]
    assert bs["gmessages"]["can_logout"] is False and bs["gmessages"]["account"] == ""
    gmessages_bridge.reset_cache()


def _wire_password_flow(fake, sent):
    def start(r):
        sent["start"] = (str(r.url.path), str(r.url.query))
        return httpx.Response(200, json={"login_id": "proc-1", "type": "user_input", "step_id": "ig.creds",
                                         "instructions": "Enter your Instagram login",
                                         "user_input": {"fields": [
                                             {"type": "username", "id": "username", "name": "Username"},
                                             {"type": "password", "id": "password", "name": "Password"}]}})

    def creds(r):
        sent["creds"] = json.loads(r.content)
        return httpx.Response(200, json={"login_id": "proc-1", "type": "user_input", "step_id": "ig.2fa",
                                         "instructions": "Enter the code",
                                         "user_input": {"fields": [{"type": "2fa_code", "id": "verification_code", "name": "Code"}]}})

    def twofa(r):
        sent["twofa"] = json.loads(r.content)
        return httpx.Response(200, json={"login_id": "proc-1", "type": "complete", "step_id": "ig.done",
                                         "complete": {"user_login_id": "login-ig-1"}})
    fake.routes[f"POST {PROV}/login/start/instagram-password"] = start
    fake.routes[f"POST {PROV}/login/step/proc-1/ig.creds/user_input"] = creds
    fake.routes[f"POST {PROV}/login/step/proc-1/ig.2fa/user_input"] = twofa


def test_password_login_with_2fa(client, fake, ig, caplog):
    caplog.set_level(logging.DEBUG)
    h = _tok(fake)
    sent = {}
    _wire_password_flow(fake, sent)
    r = client.post("/v1/messaging/bridges/instagram/login/start", headers=h, json={"method": "password"})
    j = r.json()
    assert r.status_code == 200 and j["step"] == "input" and [f["id"] for f in j["fields"]] == ["username", "password"]
    assert j["fields"][1]["kind"] == "password" and "proc-1" not in json.dumps(j)
    flow = j["flow"]
    r = client.post("/v1/messaging/bridges/instagram/login/step", headers=h,
                    json={"flow": flow, "values": {"username": "alice.invented", "password": PASSWORD, "extra": "dropped"}})
    assert r.json()["step"] == "input" and r.json()["fields"][0]["id"] == "verification_code"
    assert sent["creds"] == {"username": "alice.invented", "password": PASSWORD}      # undeclared field never forwarded
    r = client.post("/v1/messaging/bridges/instagram/login/step", headers=h, json={"flow": flow, "values": {"verification_code": CODE}})
    assert r.json() == {"flow": flow, "step": "done"}
    assert sent["twofa"] == {"verification_code": CODE}
    for needle in (PASSWORD, CODE, SECRET):
        assert needle not in r.text and needle not in caplog.text
    # the flow is over
    r = client.post("/v1/messaging/bridges/instagram/login/step", headers=h, json={"flow": flow, "values": {"verification_code": CODE}})
    assert r.status_code == 404 and r.json()["error"]["code"] == "login.unknown_flow"


def test_missing_required_field_names_only(client, fake, ig):
    h = _tok(fake)
    _wire_password_flow(fake, {})
    flow = client.post("/v1/messaging/bridges/instagram/login/start", headers=h, json={"method": "password"}).json()["flow"]
    r = client.post("/v1/messaging/bridges/instagram/login/step", headers=h, json={"flow": flow, "values": {"username": "alice.invented"}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "login.fields_missing"
    assert "alice.invented" not in r.text


def test_cookies_login_from_values_and_from_pasted_header(client, fake, ig, caplog):
    caplog.set_level(logging.DEBUG)
    h = _tok(fake)
    got = []
    fake.routes[f"POST {PROV}/login/start/instagram"] = lambda r: httpx.Response(200, json={
        "login_id": "proc-2", "type": "cookies", "step_id": "ig.cookies", "instructions": "Sign in",
        "cookies": {"url": "https://www.instagram.com/accounts/login/", "user_agent": "UA/1.0",
                    "fields": [{"id": n, "required": n != "mid"} for n in COOKIE]}})

    def cookies(r):
        got.append(json.loads(r.content))
        return httpx.Response(200, json={"login_id": "proc-2", "type": "complete", "step_id": "x", "complete": {}})
    fake.routes[f"POST {PROV}/login/step/proc-2/ig.cookies/cookies"] = cookies
    j = client.post("/v1/messaging/bridges/instagram/login/start", headers=h, json={"method": "cookies"}).json()
    assert j["step"] == "cookies" and j["login_url"].startswith("https://www.instagram.com/") and len(j["fields"]) == 5
    r = client.post("/v1/messaging/bridges/instagram/login/step", headers=h, json={"flow": j["flow"], "values": {**COOKIE, "other": "x"}})
    assert r.json()["step"] == "done" and got[0] == COOKIE
    header = "Cookie: " + "; ".join(f"{k}={v}" for k, v in COOKIE.items() if k != "mid") + "; foo=bar"
    j = client.post("/v1/messaging/bridges/instagram/login/start", headers=h, json={"method": "cookies"}).json()
    r = client.post("/v1/messaging/bridges/instagram/login/step", headers=h, json={"flow": j["flow"], "raw": header})
    assert r.json()["step"] == "done" and "mid" not in got[1] and got[1]["sessionid"] == COOKIE["sessionid"]
    for v in COOKIE.values():
        assert v not in caplog.text
    r = client.post("/v1/messaging/bridges/instagram/login/step", headers=h, json={"flow": "zzz", "raw": "not cookies at all ="})
    assert r.status_code == 422 and r.json()["error"]["code"] == "login.cookies_unreadable" and "not cookies" not in r.text


def test_wait_pending_then_done_and_cancel(client, fake, ig):
    h = _tok(fake)
    fake.routes[f"POST {PROV}/login/start/android"] = lambda r: httpx.Response(200, json={
        "login_id": "proc-3", "type": "display_and_wait", "step_id": "ig.wait", "instructions": "Approve in the Instagram app",
        "display_and_wait": {"type": "nothing"}})
    polls = iter([httpx.TimeoutException("slow"), httpx.Response(200, json={"login_id": "proc-3", "type": "complete", "step_id": "d", "complete": {}})])

    def wait(r):
        x = next(polls)
        if isinstance(x, Exception):
            raise x
        return x
    fake.routes[f"POST {PROV}/login/step/proc-3/ig.wait/display_and_wait"] = wait
    cancelled = []
    fake.routes[f"POST {PROV}/login/cancel/proc-3"] = lambda r: (cancelled.append(1), httpx.Response(200, json={}))[1]
    j = client.post("/v1/messaging/bridges/instagram/login/start", headers=h, json={"method": "android"}).json()
    assert j["step"] == "wait" and j["display"] == "nothing" and j["instructions"].startswith("Approve")
    assert client.post("/v1/messaging/bridges/instagram/login/wait", headers=h, json={"flow": j["flow"]}).json()["step"] == "pending"
    assert client.post("/v1/messaging/bridges/instagram/login/wait", headers=h, json={"flow": j["flow"]}).json()["step"] == "done"
    j = client.post("/v1/messaging/bridges/instagram/login/start", headers=h, json={"method": "android"}).json()
    assert client.post("/v1/messaging/bridges/instagram/login/cancel", headers=h, json={"flow": j["flow"]}).json() == {"ok": True}
    assert cancelled == [1]


def test_bridge_refusal_is_a_stable_code_without_free_text(client, fake, ig):
    h = _tok(fake)
    _wire_password_flow(fake, {})
    flow = client.post("/v1/messaging/bridges/instagram/login/start", headers=h, json={"method": "password"}).json()["flow"]
    fake.routes[f"POST {PROV}/login/step/proc-1/ig.creds/user_input"] = lambda r: httpx.Response(
        400, json={"errcode": "FI.MAU.IG.BAD_PASSWORD", "error": "Wrong password for alice.invented"})
    r = client.post("/v1/messaging/bridges/instagram/login/step", headers=h,
                    json={"flow": flow, "values": {"username": "alice.invented", "password": PASSWORD}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "login.rejected"
    assert "alice.invented" not in r.text and PASSWORD not in r.text
    fake.routes[f"POST {PROV}/login/step/proc-1/ig.creds/user_input"] = lambda r: httpx.Response(401, json={"errcode": "M_UNKNOWN_TOKEN"})
    r = client.post("/v1/messaging/bridges/instagram/login/step", headers=h,
                    json={"flow": flow, "values": {"username": "a", "password": "b"}})
    assert r.status_code == 502 and r.json()["error"]["code"] == "bridge.auth_failed"


def test_start_overrides_an_expired_login(client, fake, ig):
    whoami, _ = ig
    whoami([_login("BAD_CREDENTIALS")])
    sent = {}
    _wire_password_flow(fake, sent)
    client.post("/v1/messaging/bridges/instagram/login/start", headers=_tok(fake), json={"method": "password"})
    assert "login_id=login-ig-1" in sent["start"][1]


def test_logout_needs_confirm_and_is_idempotent(client, fake, ig):
    whoami, _ = ig
    h = _tok(fake)
    out = []
    fake.routes[f"POST {PROV}/logout/login-ig-1"] = lambda r: (out.append(str(r.url.query)), httpx.Response(200, json={}))[1]
    whoami([_login("CONNECTED")])
    r = client.post("/v1/messaging/bridges/instagram/logout", headers=h, json={})
    assert r.status_code == 422 and r.json()["error"]["code"] == "login.confirm_required" and not out
    r = client.post("/v1/messaging/bridges/instagram/logout", headers=h, json={"confirm": True})
    assert r.json() == {"ok": True, "unlinked": 1} and "%40erin%3Aexample.org" in out[0]
    whoami([])
    assert client.post("/v1/messaging/bridges/instagram/logout", headers=h, json={"confirm": True}).json() == {"ok": True, "unlinked": 0}


def test_body_limits(client, fake, ig):
    h = _tok(fake)
    r = client.post("/v1/messaging/bridges/instagram/login/step", headers=h, content=b"x" * (bp.MAX_BODY + 1))
    assert r.status_code == 413
    r = client.post("/v1/messaging/bridges/instagram/login/start", headers=h, content=b"[1]")
    assert r.status_code == 400
