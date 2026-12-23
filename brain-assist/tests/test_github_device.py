# SPDX-License-Identifier: MPL-2.0
"""«Connetti GitHub» through the DEVICE FLOW (SPEC §996, assist/code/github_users.py).

An install with only the App's public client id: no client secret, no callback,
no private key. A fake GitHub answers the device-code and token endpoints.

Fictional people (alice, bob) only."""
import json
import logging
import sqlite3
import time
from urllib.parse import parse_qs

import httpx
import pytest

from conftest import bearer

from assist.code import forges
from assist.code import github_app as ga
from assist.code import github_users as gu

API, WEB = "api.github.test", "github.test"
SECRET = "s" * 40
ALICE = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "alice@example.org"}
BOB = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "bob@example.org"}
EMAILS = {"alice@example.org": "alice", "bob@example.org": "bob"}
HA = bearer("sbmcp_alice")
CID = "Iv23.public"
DEV_CODE, USER_CODE = "dc_0123456789abcdef0123456789abcdef01234567", "WDJB-MJHT"
UTOK, RTOK = "ghu_alice_device_token_0001", "ghr_alice_device_refresh_0001"


@pytest.fixture
def dev(fake, monkeypatch, tmp_path):
    for k, v in {"GITHUB_APP_CLIENT_ID": CID, "GITHUB_APP_SLUG": "eri-test",
                 "GITHUB_APP_STORE": str(tmp_path / "app.sqlite"), "MCP_SECRET_KEY": "k" * 40,
                 "CODE_GITHUB_API": f"https://{API}", "CODE_GITHUB_WEB": f"https://{WEB}",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_RUNNER_URL": "http://runner",
                 "CODE_RUNNER_TOKEN": "rt-secret", "CODE_OWNERS": "alice,bob", "CODE_WATCH": "0",
                 "ASSIST_PROXY_SECRET": SECRET, "SPACES_ENABLED": "1"}.items():
        monkeypatch.setenv(k, v)
    for k in ("GITHUB_APP_ID", "GITHUB_APP_ENABLED", "MCP_SECRET_KEY_FILE", "GITHUB_APP_PRIVATE_KEY",
              "GITHUB_APP_PRIVATE_KEY_FILE", "GITHUB_APP_CLIENT_SECRET", "GITHUB_APP_CLIENT_SECRET_FILE",
              "GITHUB_APP_CALLBACK_URL"):
        monkeypatch.delenv(k, raising=False)
    ga.reset()
    from assist import spaces
    spaces._cache.clear()
    gu._MIGRATED.clear()
    gu._DEV_LOCKS.clear()
    fake.users = [{"user_id": u, "display_name": u.capitalize(), "kind": "human", "is_admin": u == "alice"}
                  for u in ("alice", "bob")]
    for u in ("alice", "bob"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")

    def by_email(req):
        from urllib.parse import unquote
        uid = EMAILS.get(unquote(req.url.path.rsplit("/", 1)[-1]))
        return httpx.Response(200, json={"user_id": uid, "scopes": [uid] if uid else []})
    for e in EMAILS:
        fake.routes[f"GET mem0/v1/users/by-email/{e}"] = by_email

    box = {"_fake": fake, "start": [], "poll": [], "script": [], "refresh": [], "revoked": 0, "start_answer": None,
           "installs": [{"id": 77, "account": {"login": "acme-care", "type": "Organization"},
                         "repository_selection": "selected",
                         "html_url": "https://github.test/organizations/acme-care/settings/installations/77"}]}

    def form(req):
        return {k: v[0] for k, v in parse_qs(req.content.decode()).items()}

    def start(req):
        box["start"].append(form(req))
        if box["start_answer"] is not None:
            return httpx.Response(200, json=box["start_answer"])
        return httpx.Response(200, json={"device_code": DEV_CODE, "user_code": USER_CODE,
                                         "verification_uri": f"https://{WEB}/login/device",
                                         "expires_in": 900, "interval": 5})
    fake.routes[f"POST {WEB}/login/device/code"] = start

    def token(req):
        f = form(req)
        assert f["client_id"] == CID and "client_secret" not in f      # never a secret
        if f.get("grant_type") == "refresh_token":
            box["refresh"].append(f)
            if f.get("refresh_token") != RTOK:
                return httpx.Response(200, json={"error": "bad_refresh_token"})
            return httpx.Response(200, json={"access_token": "ghu_alice_refreshed_0002", "expires_in": 28800,
                                             "refresh_token": "ghr_alice_refresh_0002",
                                             "refresh_token_expires_in": 15897600})
        box["poll"].append(f)
        assert f["grant_type"] == gu.DEVICE_GRANT and f["device_code"] == DEV_CODE
        step = box["script"].pop(0) if box["script"] else {"error": "authorization_pending"}
        return httpx.Response(200, json=step)
    fake.routes[f"POST {WEB}/login/oauth/access_token"] = token

    def me(req):
        if not str(req.headers.get("authorization") or "").startswith("Bearer ghu_"):
            return httpx.Response(401, json={})
        return httpx.Response(200, json={"login": "alice-gh", "id": 9001, "name": "Alice Example",
                                         "avatar_url": "https://avatars.github.test/u/9001"})
    fake.routes[f"GET {API}/user"] = me
    fake.routes["GET avatars.github.test/u/9001"] = lambda r: httpx.Response(
        200, content=b"\x89PNG-fake", headers={"content-type": "image/png"})
    fake.routes[f"GET {API}/user/installations"] = lambda r: httpx.Response(
        200, json={"total_count": len(box["installs"]), "installations": box["installs"]})

    def revoke(req):
        box["revoked"] += 1
        return httpx.Response(204)
    fake.routes[f"DELETE {API}/applications/{CID}/grant"] = revoke
    return box


OK = {"access_token": UTOK, "expires_in": 28800, "refresh_token": RTOK, "refresh_token_expires_in": 15897600,
      "token_type": "bearer", "scope": ""}


def _due(fid, back=1.0):
    """Let the server's own interval elapse (the test does not sleep)."""
    c = sqlite3.connect(ga._path())
    c.execute("UPDATE gh_device SET next_poll=? WHERE id=?", (time.time() - back, fid))
    c.commit()
    c.close()


def _start(client, h=ALICE):
    r = client.post("/v1/github/device/start", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _poll(client, fid, h=ALICE, due=True):
    if due:
        _due(fid)
    return client.post(f"/v1/github/device/{fid}/poll", headers=h)


def test_start_shows_the_code_and_never_the_device_code(client, dev, caplog):
    caplog.set_level(logging.DEBUG)
    st = client.get("/v1/github", headers=ALICE).json()
    assert st["available"] is True and st["methods"] == {"web": False, "device": True}
    d = _start(client)
    assert d["user_code"] == USER_CODE and d["verification_uri"] == f"https://{WEB}/login/device"
    assert d["state"] == "pending" and d["interval"] == 5 and 0 < d["expires_in"] <= 900
    assert d["install_url"] == f"https://{WEB}/apps/eri-test/installations/new"
    assert dev["start"] == [{"client_id": CID, "scope": "offline_access"}]
    assert DEV_CODE not in json.dumps(d) + caplog.text
    raw = json.dumps([list(x) for x in sqlite3.connect(ga._path()).execute("SELECT * FROM gh_device")])
    assert DEV_CODE not in raw                                      # encrypted at rest


def test_config_unset_hides_the_flow(client, dev, monkeypatch):
    monkeypatch.delenv("GITHUB_APP_CLIENT_ID")
    assert client.get("/v1/github", headers=ALICE).json()["available"] is False
    r = client.post("/v1/github/device/start", headers=ALICE)
    assert r.status_code == 409 and r.json()["error"]["code"] == "github.unavailable"


def test_no_key_no_flow(client, dev, monkeypatch):
    monkeypatch.delenv("MCP_SECRET_KEY")
    assert client.get("/v1/github", headers=ALICE).json()["available"] is False


def test_pending_then_success_saves_encrypted_and_wires_eri_code(client, dev, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    fid = _start(client)["flow_id"]
    dev["script"] = [{"error": "authorization_pending"}, OK]
    r = _poll(client, fid).json()
    assert r["state"] == "pending" and r["user_code"] == USER_CODE
    out = _poll(client, fid).json()
    assert out["state"] == "done"
    st = out["status"]
    assert st["connected"] is True and st["login"] == "alice-gh" and st["name"] == "Alice Example"
    assert st["avatar_url"].startswith("data:image/png;base64,") and st["flow"] == "device"
    assert [i["id"] for i in st["installations"]] == [77]
    blob = json.dumps(out) + json.dumps(client.get("/v1/github", headers=ALICE).json()) + caplog.text
    for secret in (UTOK, RTOK, DEV_CODE):
        assert secret not in blob
    raw = json.dumps([list(x) for x in sqlite3.connect(ga._path()).execute("SELECT * FROM gh_users")])
    assert UTOK not in raw and RTOK not in raw and "alice-gh" in raw
    row = gu._conn_row("alice")                       # ERI Code takes it like a token
    assert row["kind"] == "app_user" and row["token_enc"] == "" and forges.token_of(row) == UTOK
    assert forges.forge_for(row, "acme-care", "app")["username"] == "x-access-token"
    assert gu.author("alice")["email"] == "9001+alice-gh@users.noreply.github.com"
    assert "github.audit device.connected user=alice login=alice-gh" in caplog.text
    # the device code is gone once used
    c = sqlite3.connect(ga._path())
    assert c.execute("SELECT device_enc FROM gh_device WHERE id=?", (fid,)).fetchone()[0] is None


def test_the_server_enforces_the_interval_whatever_the_client_does(client, dev):
    fid = _start(client)["flow_id"]
    a = _poll(client, fid, due=False).json()          # right after start: GitHub is not called
    b = _poll(client, fid, due=False).json()
    assert a["state"] == b["state"] == "pending" and a["retry_in"] > 0
    assert dev["poll"] == []
    _poll(client, fid)
    assert len(dev["poll"]) == 1
    _poll(client, fid, due=False)
    assert len(dev["poll"]) == 1                      # the interval restarted


def test_slow_down_adds_five_seconds(client, dev):
    fid = _start(client)["flow_id"]
    dev["script"] = [{"error": "slow_down", "interval": 10}]
    r = _poll(client, fid).json()
    assert r["state"] == "pending" and r["interval"] == 10 and r["retry_in"] >= 9
    dev["script"] = [{"error": "slow_down"}]          # GitHub gave no interval: +5 on ours
    assert _poll(client, fid).json()["interval"] == 15


@pytest.mark.parametrize("err,state,code", [("access_denied", "denied", "denied"),
                                             ("expired_token", "expired", "expired"),
                                             ("device_flow_disabled", "error", "github.device_disabled"),
                                             ("incorrect_client_credentials", "error", "github.oauth")])
def test_terminal_states(client, dev, err, state, code):
    fid = _start(client)["flow_id"]
    dev["script"] = [{"error": err}]
    r = _poll(client, fid).json()
    assert r["state"] == state and r["error"] == code
    n = len(dev["poll"])
    assert _poll(client, fid).json()["state"] == state          # terminal: GitHub is not asked again
    assert len(dev["poll"]) == n
    assert client.get("/v1/github", headers=ALICE).json()["connected"] is False


def test_the_flow_expires_by_our_own_clock(client, dev):
    fid = _start(client)["flow_id"]
    c = sqlite3.connect(ga._path())
    c.execute("UPDATE gh_device SET expires_at=? WHERE id=?", (time.time() - 1, fid))
    c.commit()
    r = _poll(client, fid).json()
    assert r["state"] == "expired" and dev["poll"] == []


def test_device_flow_disabled_on_start(client, dev):
    dev["start_answer"] = {"error": "device_flow_disabled", "error_description": "x"}
    r = client.post("/v1/github/device/start", headers=ALICE)
    assert r.status_code == 409 and r.json()["error"]["code"] == "github.device_disabled"


def test_a_foreign_verification_uri_is_replaced(client, dev):
    dev["start_answer"] = {"device_code": DEV_CODE, "user_code": USER_CODE, "expires_in": 900, "interval": 5,
                           "verification_uri": "https://evil.example.net/login/device"}
    assert _start(client)["verification_uri"] == f"https://{WEB}/login/device"


def test_flows_belong_to_the_person_and_the_dashboard_session(client, dev):
    fid = _start(client)["flow_id"]
    r = client.post(f"/v1/github/device/{fid}/poll", headers=BOB)       # bob cannot poll alice's flow
    assert r.status_code == 404 and r.json()["error"]["code"] == "github.no_flow"
    assert client.delete(f"/v1/github/device/{fid}", headers=BOB).status_code == 404
    # a bearer token (an agent) can neither start nor poll
    r = client.post("/v1/github/device/start", headers=HA)
    assert r.status_code == 403 and r.json()["error"]["code"] == "github.web_only"
    r = client.post(f"/v1/github/device/{fid}/poll", headers=HA)
    assert r.status_code == 403


def test_isolation_between_people(client, dev):
    fid = _start(client)["flow_id"]
    dev["script"] = [OK]
    assert _poll(client, fid).json()["state"] == "done"
    assert client.get("/v1/github", headers=BOB).json()["connected"] is False
    assert gu.user_row("bob") is None and gu._conn_row("bob") is None
    assert client.delete("/v1/github", headers=BOB).json() == {"connected": False, "revoked": False}
    assert client.get("/v1/github", headers=ALICE).json()["connected"] is True


def test_starts_are_rate_limited_and_a_new_start_cancels_the_old(client, dev):
    first = _start(client)["flow_id"]
    for _ in range(gu.DEVICE_START_MAX - 1):
        _start(client)
    r = client.post("/v1/github/device/start", headers=ALICE)
    assert r.status_code == 429 and r.json()["error"]["code"] == "github.rate_limited"
    assert _poll(client, first).json()["state"] == "cancelled"
    assert client.post("/v1/github/device/start", headers=BOB).status_code == 200      # per person


def test_cancel(client, dev):
    fid = _start(client)["flow_id"]
    assert client.delete(f"/v1/github/device/{fid}", headers=ALICE).json() == {"cancelled": True}
    assert _poll(client, fid).json()["state"] == "cancelled"


def test_github_unreachable_is_bounded(client, dev, fake):
    fid = _start(client)["flow_id"]

    def boom(req):
        raise httpx.ConnectError("down")
    fake.routes[f"POST {WEB}/login/oauth/access_token"] = boom
    got = [_poll(client, fid).json() for _ in range(gu.DEVICE_FAILS_MAX)]
    assert [g["state"] for g in got[:-1]] == ["pending"] * (gu.DEVICE_FAILS_MAX - 1)
    assert got[-1]["state"] == "error" and got[-1]["error"] == "github.unreachable"


def _connected(client, dev):
    fid = _start(client)["flow_id"]
    dev["script"] = [OK]
    assert _poll(client, fid).json()["state"] == "done"


def _age(seconds_left):
    c = sqlite3.connect(ga._path())
    c.execute("UPDATE gh_users SET access_exp=? WHERE user_id='alice'", (time.time() + seconds_left,))
    c.commit()
    c.close()


def test_refresh_without_any_secret_keeps_the_connection(client, dev):
    import asyncio
    _connected(client, dev)
    assert gu.oauth() is None                              # no App, no secret on this instance
    _age(60)                                               # inside the 10-minute margin
    got = asyncio.run(gu.user_token("alice"))
    assert got is not None and got[0] == "ghu_alice_refreshed_0002"
    assert dev["refresh"] and dev["refresh"][0]["refresh_token"] == RTOK
    row = gu.user_row("alice")
    assert not row["broken"] and forges.token_of(gu._conn_row("alice")) == "ghu_alice_refreshed_0002"
    raw = json.dumps([list(x) for x in sqlite3.connect(ga._path()).execute("SELECT * FROM gh_users")])
    assert "ghu_alice_refreshed_0002" not in raw and "ghr_alice_refresh_0002" not in raw
    assert client.get("/v1/github", headers=ALICE).json()["connected"] is True


def test_a_refused_refresh_marks_needs_reconnect_never_silent(client, dev):
    import asyncio
    _connected(client, dev)
    c = sqlite3.connect(ga._path())
    c.execute("UPDATE gh_users SET access_exp=? WHERE user_id='alice'", (time.time() - 5,))
    c.commit()
    c.close()
    from assist.mcp_client import crypto
    c = sqlite3.connect(ga._path())
    c.execute("UPDATE gh_users SET refresh_enc=? WHERE user_id='alice'", (crypto.encrypt("ghr_revoked_elsewhere"),))
    c.commit()
    c.close()
    assert asyncio.run(gu.user_token("alice")) is None
    st = client.get("/v1/github", headers=ALICE).json()
    assert st["connected"] is False and st["broken"] == "refresh_refused" and st["available"] is True
    assert gu._conn_row("alice") is not None
    assert json.loads(gu._conn_row("alice")["check_json"])["ok"] is False
    with pytest.raises(forges.ApiError) as e:
        asyncio.run(forges.ready(gu._conn_row("alice")))
    assert e.value.code == "github.reconnect"
    # the person connects again with the device flow and is whole
    _connected(client, dev)
    assert client.get("/v1/github", headers=ALICE).json()["connected"] is True


def test_disconnect_without_a_secret_forgets_locally_and_points_to_github(client, dev):
    _connected(client, dev)
    r = client.delete("/v1/github", headers=ALICE).json()
    assert r["connected"] is False and r["revoked"] is False
    assert r["revoke_url"] == "https://github.com/settings/apps/authorizations"
    assert dev["revoked"] == 0                              # impossible without the secret: never attempted
    assert gu.user_row("alice") is None and gu._conn_row("alice") is None
    assert client.get("/v1/github", headers=ALICE).json()["connected"] is False


def test_disconnect_revokes_remotely_when_the_install_has_the_secret(client, dev, monkeypatch, tmp_path):
    pem = tmp_path / "app.pem"
    from test_github_connect import _pem
    pem.write_text(_pem())
    for k, v in {"GITHUB_APP_ID": "4242", "GITHUB_APP_CLIENT_SECRET": "csec-env",
                 "GITHUB_APP_PRIVATE_KEY_FILE": str(pem),
                 "GITHUB_APP_CALLBACK_URL": "https://brain.example.org/"}.items():
        monkeypatch.setenv(k, v)
    ga.reset()
    _connected(client, dev)
    r = client.delete("/v1/github", headers=ALICE).json()
    assert r == {"connected": False, "revoked": True} and dev["revoked"] == 1


def test_the_listing_shows_the_flow_and_installs_filter_is_per_token(client, dev):
    _connected(client, dev)
    st = client.get("/v1/github", headers=ALICE).json()
    assert st["installations"][0]["account"] == "acme-care" and st["revoke_url"].startswith("https://github.com/")
    dev["installs"].clear()
    assert client.post("/v1/github/sync", headers=ALICE).json()["installations"] == []


def test_integrations_and_chat_tools_follow_the_device_flow(client, dev):
    from assist.tools import github as tg
    from assist.auth import Principal
    assert gu.available() is True
    _connected(client, dev)
    p = Principal(user_id="alice", scopes=("alice",), token_name="web:alice", declared_scope="alice")
    assert tg.offer(p, None)


def test_space_links_are_refused_on_a_device_only_install(client, dev):
    # no private key here: an installation token can never be minted, so the link would be a trap
    ws = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
    assert gu.installation_links() is False
    _connected(client, dev)
    from test_github_connect import _ctx
    fake = dev["_fake"]
    fake.routes[f"GET mem0/v1/internal/spaces/{ws}/context"] = lambda r: _ctx(r.url.params.get("as_user"))
    st = client.get(f"/v1/github/spaces/{ws}", headers=ALICE).json()
    assert st["available"] == [] and st["can_manage"] is False
    r = client.post(f"/v1/github/spaces/{ws}/installations", headers=ALICE, json={"installation_id": 77})
    assert r.status_code == 409 and r.json()["error"]["code"] == "github.no_app_key"


def test_a_web_reconnect_replaces_the_device_flow_marker(client, dev, monkeypatch, tmp_path):
    """A person first connected by device, later through the web sign-in: the row must say `web`, or the
    refresh would go without the secret GitHub demands for web-flow tokens."""
    import asyncio
    _connected(client, dev)
    assert gu.user_row("alice")["flow"] == "device"
    pem = tmp_path / "app.pem"
    from test_github_connect import _pem
    pem.write_text(_pem())
    for k, v in {"GITHUB_APP_ID": "4242", "GITHUB_APP_CLIENT_SECRET": "csec-env",
                 "GITHUB_APP_PRIVATE_KEY_FILE": str(pem),
                 "GITHUB_APP_CALLBACK_URL": "https://brain.example.org/"}.items():
        monkeypatch.setenv(k, v)
    ga.reset()
    assert gu.oauth() is not None
    sent = []

    def token(req):
        f = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        sent.append(f)
        if f.get("grant_type") == "refresh_token":
            return httpx.Response(200, json={"access_token": "ghu_w2", "expires_in": 28800,
                                             "refresh_token": "ghr_w2", "refresh_token_expires_in": 15897600})
        return httpx.Response(200, json=OK)
    dev["_fake"].routes[f"POST {WEB}/login/oauth/access_token"] = token
    d = client.post("/v1/github/connect", headers=ALICE).json()
    r = client.post("/v1/github/callback", headers=ALICE, json={"state": d["state"], "code": "good-code"})
    assert r.status_code == 200
    assert gu.user_row("alice")["flow"] == "web" and sent[0]["client_secret"] == "csec-env"
    _age(60)
    assert asyncio.run(gu.user_token("alice")) is not None
    assert sent[-1]["grant_type"] == "refresh_token" and sent[-1]["client_secret"] == "csec-env"
