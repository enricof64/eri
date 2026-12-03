# SPDX-License-Identifier: AGPL-3.0-only
"""Credential hand-off, brain-assist's half (SPEC §232): a BLIND relay, with the REAL agent protocol code.

The browser service is a fake (httpx.MockTransport) that runs the agent's actual
`CredentialService` (browser-agent/browser_agent) against a fake page, and the person's
phone is the reference client. Nothing here needs Chromium; the real DOM is covered by
`browser_agent.credential_selftest` in the built image.

The CANARY: sentinel user name / password / one-time code go through the whole chain; then
every place brain-assist writes or returns anything is searched for them. Threshold zero.
Fictional people only: alice, bob."""
import asyncio
import base64
import json
import os
import re
import sqlite3
import sys
import time
from urllib.parse import quote, quote_plus

import httpx
import pytest

from conftest import bearer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "browser-agent"))
from browser_agent import credcrypto as cc  # noqa: E402   (the agent's own crypto: never skipped)
from browser_agent import credential_refclient as ref  # noqa: E402
from browser_agent import credentials as agent  # noqa: E402

from assist import approval_policy, approvals, egress, notify, orchestrator  # noqa: E402
from assist.auth import Principal  # noqa: E402
from assist.browser import credentials as cred  # noqa: E402
from assist.browser import state  # noqa: E402
from assist.tools import REGISTRY, ToolContext, visible  # noqa: E402

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
ORIGIN = "https://login.example.org"
U, P, T = "canary-user-7f3a91", "Cn!7f3a91-pw/+=x", "CANARY-OTP-7f3a91"


class FakePage(agent.Driver):
    def __init__(self):
        self.url = ORIGIN + "/login"
        self.navs = []
        self.filled = []                    # every value the page ever received (never cleared)
        self.dom = {}                       # what the fake login page received: the ONLY legitimate home of the values
        self.after = {"has_pw": False, "has_otp": False, "same_origin": True, "kept": False}
        self.gate = {"ok": True}
        self.page_ref = object()
        self.user = False
        self.payment = False

    @property
    def holder_is_user(self):
        return self.user

    async def top_url(self): return self.url
    async def has_payment(self): return self.payment
    def mark(self): return len(self.navs)
    def urls_since(self, mark): return list(self.navs[mark:])
    async def probe(self, want): return self.gate
    async def fill(self, name, value):
        self.filled.append(value)
        self.dom[name] = value
        return True
    async def submit(self, name): pass
    async def observe(self): return dict(self.after)
    async def clear(self): self.dom = {}


class FakeBrowser:
    """The browser-agent API for brain-assist's calls; the credential routes run the agent's real service."""

    def __init__(self, svc):
        self.svc = svc
        self.sessions = {}
        self.pages = {}
        self.n = 0
        self.bodies = []            # every request body brain-assist sent
        self.requests = 0

    async def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        body = json.loads(req.content) if req.content else {}
        self.bodies.append((path, req.content))
        owner = body.get("owner") or req.url.params.get("owner")
        if req.method == "POST" and path == "/sessions":
            self.n += 1
            sid = f"{self.n:032x}"
            self.sessions[sid] = owner
            self.pages[sid] = FakePage()
            return httpx.Response(200, json={"id": sid, "url": ORIGIN + "/login", "title": "Login", "events": []})
        m = re.match(r"^/sessions/([0-9a-f]+)(/.*)?$", path)
        if not m or self.sessions.get(m.group(1)) != owner:
            return httpx.Response(404, json={"error": {"code": "not_found", "message": "browser session not found"}})
        sid, sub = m.group(1), m.group(2) or ""
        page = self.pages[sid]
        if req.method == "GET" and not sub:
            return httpx.Response(200, json={"id": sid, "url": page.url, "title": "Login"})
        if sub == "/navigate":
            page.url = body["url"]
            return httpx.Response(200, json={"url": page.url, "title": "Login", "events": []})
        if sub == "/screenshot":
            assert body.get("audience") in ("person", "model", None)
            return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})
        if sub == "/credentials/request":
            self.requests += 1
            try:
                out = await self.svc.request(page, owner, sid)
            except cc.CredError as e:
                return httpx.Response(409, json={"error": {"code": "credential", "message": "no credential request now"}})
            return httpx.Response(200, json=out)
        if sub == "/credentials/fill":
            res = await self.svc.fill(page, owner, sid, body["envelope"])
            return httpx.Response(200, json={"result": res})
        return httpx.Response(404, json={"error": {"code": "x", "message": "unmocked " + sub}})


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None, **kw):
        self.sent.append({"user_id": user_id, "payload": payload, "category": category})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1")


@pytest.fixture
def env(fake, monkeypatch, tmp_path):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    monkeypatch.setenv("BROWSER_URL", "http://browser")
    monkeypatch.setenv("BROWSER_TOKEN", "btok")
    monkeypatch.setenv("CREDENTIAL_HANDOFF", "1")
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice,app-bob")
    monkeypatch.setenv("OPS_OWNERS", "alice")
    monkeypatch.setenv("APPROVAL_POLICY_STORE", str(tmp_path / "policy.json"))
    adir = str(tmp_path / "agent")
    phone = ref.Phone()
    cc.pair_finish(adir, phone.pair(cc.pair_start(adir, "alice")))
    svc = agent.CredentialService(adir, allowlist=[ORIGIN])
    fb = FakeBrowser(svc)
    orig = fake.handler

    async def handler(req):
        if req.url.host == "browser":
            return await fb.handler(req)
        return orig(req)
    from assist import http
    http.reset(httpx.MockTransport(handler))
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    notes = []
    monkeypatch.setattr(orchestrator, "note_to_sessions", lambda *a, **k: notes.append(repr((a, k))))
    state.reset()
    cred._ENVELOPES.clear()
    cred._WINDOWS.clear()
    yield {"fb": fb, "notify": fn, "phone": phone, "svc": svc, "notes": notes, "dir": tmp_path}
    state.reset()
    cred._ENVELOPES.clear()


def ctx(who="alice", channel=None, conv="c1"):
    p = Principal(who, (who,), f"app-{who}", who)
    c = ToolContext(principal=p, channel=channel if channel is not None else {"client": "chat"},
                    conversation={"id": f"{conv}-{who}", "owner": who})
    c.messages = []
    return c


def run(c, **args):
    return asyncio.run(REGISTRY["credentials_for_page"].handler(c, args))


def open_page(env, c=None):
    """The conversation has a browser tab on the login page."""
    c = c or ctx()
    r = asyncio.run(cred.client.call("POST", "/sessions", c.principal.user_id))
    state.bind(c, r["id"])
    return c


def pending(who="alice"):
    return approvals._rows("SELECT * FROM approvals WHERE owner=? AND status='pending' AND kind='credential'", (who,))


def wait(aid, want="executed", timeout=5):
    end = time.time() + timeout
    while time.time() < end and (approvals.get(aid) or {}).get("status") != want:
        time.sleep(0.02)
    return approvals.get(aid)


def fetch(client, aid=None, who=A):
    r = client.get(f"/v1/app/credentials/{aid}" if aid else "/v1/app/credentials/pending", headers=who)
    return r


def answer(env, client, aid, values, who=A, phone=None, **over):
    """The phone: fetch the request, verify the AGENT's signature, seal, post."""
    r = fetch(client, aid, who)
    assert r.status_code == 200, r.text
    v = r.json()
    env_ = (phone or env["phone"]).approve({"blob": v["blob"], "sig": v["sig"]}, values, expect_origin=ORIGIN)
    body = {"nonce": v["nonce"], "envelope": env_}
    body.update(over)
    return client.post(f"/v1/app/credentials/{aid}/envelope", headers=who, json=body)


# ── flag, offering, arguments, channels ─────────────────────────────────────

def test_flag_off_nothing_exists(env, client, monkeypatch):
    c = open_page(env)
    monkeypatch.setenv("CREDENTIAL_HANDOFF", "0")
    assert run(c) == cred.TXT_OFF
    assert env["fb"].requests == 0 and pending() == []
    p = Principal("alice", ("alice",), "app-alice", "alice")
    assert visible(["credentials_for_page"], p) == []
    assert client.get("/v1/app/credentials/pending", headers=A).status_code == 404
    assert client.post("/v1/app/credentials/" + "0" * 32 + "/envelope", headers=A, json={}).status_code in (404, 422)


def test_default_is_off(monkeypatch):
    monkeypatch.delenv("CREDENTIAL_HANDOFF", raising=False)
    assert cred.enabled() is False


def test_offered_when_on_never_unattended(env):
    p = Principal("alice", ("alice",), "app-alice", "alice")
    assert visible(["credentials_for_page"], p) == ["credentials_for_page"]
    assert "credentials_for_page" not in egress.unattended_tools(["web_search", "credentials_for_page"])
    assert "credentials_for_page" in egress.BROWSER_TOOLS and "credentials_for_page" not in egress.AUTORESUME_AGENT_TOOLS
    assert REGISTRY["credentials_for_page"].parameters == {"type": "object", "properties": {}, "required": []}


def test_arguments_change_nothing(env):
    c = open_page(env)
    out = run(c, url="https://evil.example/", item="bank", field="password", origin="https://evil.example",
              username="x", password="y")
    assert out == cred.TXT_WAITING
    row = pending()[0]
    assert json.loads(row["payload"])["origin"] == ORIGIN and row["arg"] == "login.example.org"
    assert "evil" not in json.dumps(dict(row))


@pytest.mark.parametrize("channel", [
    {"channel": "whatsapp", "client": "whatsapp"}, {"channel": "proactive"}, {"channel": "schedule"},
    {"client": "chat", "auto_resume": True}, {"channel": "mail", "client": "mail"}, {"channel": "voice-bot"}])
def test_refused_where_nobody_is_watching(env, channel):
    c = open_page(env, ctx(channel=channel))
    assert run(c) == cred.TXT_CHANNEL
    assert env["fb"].requests == 0 and pending() == []


def test_v4h1_nameless_caller_is_not_interactive_and_one_list(env):
    """V4-H1 (2): no channel AND no client = refused; the list is the approval policy's own."""
    from assist import approval_policy
    assert cred.INTERACTIVE is approval_policy.INTERACTIVE_CHANNELS and "" not in cred.INTERACTIVE
    c = open_page(env, ctx(channel={}))
    assert run(c) == cred.TXT_CHANNEL and env["fb"].requests == 0
    c = open_page(env, ctx(channel={"channel": ""}, conv="c9"))
    assert run(c) == cred.TXT_CHANNEL
    for ok in ({"channel": "app"}, {"client": "chat"}, {"client": "assist"}):
        assert cred._interactive(ctx(channel=ok)) is True
    assert cred._interactive(ctx(channel={"channel": "code"})) is False


def test_work_space_and_service_tokens_refused(env):
    c = open_page(env)
    c.principal = Principal("alice", ("alice",), "svc", "all", unrestricted=True)
    assert run(c) == cred.TXT_CHANNEL
    assert env["fb"].requests == 0


def test_no_tab_and_blocked_origin(env):
    assert run(ctx()) == cred.TXT_NO_PAGE
    c = open_page(env)
    env["fb"].pages[state.current(c).bsid].url = "https://other.example.net/login"
    assert run(c) == cred.TXT_BLOCKED and pending() == []
    env["fb"].pages[state.current(c).bsid].url = ORIGIN + "/pay"
    env["fb"].pages[state.current(c).bsid].payment = True
    assert run(c) == cred.TXT_BLOCKED


# ── the approval ────────────────────────────────────────────────────────────

def test_card_shows_the_signed_origin_and_nothing_secret(env, client):
    c = open_page(env)
    assert run(c) == cred.TXT_WAITING
    row = pending()[0]
    assert row["kind"] == "credential" and row["verb"] == "credential"
    assert row["expires"] - row["created"] <= cred.TTL_S + 1
    card = approvals.card(row, c.principal)
    assert card["params"] == {"sito": ORIGIN, "pagina": ORIGIN + "/login"} and ORIGIN + "/login" in card["body"] and "image" in card
    meta = json.loads(row["params"])
    assert "remember" not in meta and "remember" not in card
    # the blob in the payload IS what the agent signed
    v = fetch(client, row["id"]).json()
    f = env["phone"].inspect({"blob": v["blob"], "sig": v["sig"]})
    assert f["origin"] == ORIGIN and v["origin_hint"] == ORIGIN
    # the push says the same, with fixed text
    push = env["notify"].sent[-1]["payload"]
    assert ORIGIN in json.dumps(push) and "password" not in json.dumps(push).lower().replace("the password", "")


def test_never_automatic_never_rememberable(env, monkeypatch, tmp_path):
    p = Principal("alice", ("alice",), "app-alice", "alice")
    (tmp_path / "policy.json").write_text(json.dumps({"enabled": True, "rules": {
        "mcp:media.read": "auto", "credential:login.example.org": "auto"}}))
    d = approval_policy.evaluate(p, kind="credential", arg="login.example.org", args={})
    assert d.action == "ask" and "credential" in d.reason
    assert approval_policy.never("credential:login.example.org")
    assert "credential" in approval_policy.NEVER_KINDS
    with pytest.raises(ValueError):
        asyncio.run(approvals.record_auto(p, {}, None, "credential", "credential", "x", "x", {}, "rule"))
    # a request for «remember» is dropped
    res = asyncio.run(approvals.create_custom(p, {"client": "chat"}, None, "credential", "credential", "h.example.org",
                                              "l", {"origin": ORIGIN}, "t", "b", "browser", remember="always"))
    assert "remember" not in json.loads(approvals.get(res["row"]["id"])["params"])


def test_generic_approve_is_refused_deny_works(env, client):
    c = open_page(env)
    run(c)
    row = pending()[0]
    r = client.post(f"/v1/app/approvals/{row['id']}", headers=A, json={"decision": "approve", "nonce": row["nonce"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "approvals.credential_relay"
    assert approvals.get(row["id"])["status"] == "pending" and env["svc"]._pending
    r = client.post(f"/v1/app/approvals/{row['id']}", headers=A, json={"decision": "deny", "nonce": row["nonce"]})
    assert r.status_code == 200 and approvals.get(row["id"])["status"] == "denied"


def test_only_the_owners_phone_can_answer(env, client):
    c = open_page(env)
    run(c)
    row = pending()[0]
    assert fetch(client, row["id"], B).status_code in (403, 404)            # bob: not the owner of anything here
    assert client.get("/v1/app/credentials/pending", headers=B).status_code in (403, 404)
    # a web login (no phone key) is not the phone
    web = Principal("alice", ("alice",), "web:alice", "alice", identity_source="oidc")
    assert approvals.viewer_can_approve(row, web) is False
    assert approvals.viewer_can_approve(row, Principal("alice", ("alice",), "app-alice", "alice")) is True
    assert approvals.viewer_can_approve(row, Principal("alice", ("alice",), "other-agent", "alice")) is False


# ── the relay ───────────────────────────────────────────────────────────────

def test_full_chain_logged_in(env, client):
    c = open_page(env)
    run(c)
    row = pending()[0]
    r = answer(env, client, row["id"], {"username": U, "password": P})
    assert r.status_code == 200 and r.json() == {"ok": True, "status": "approved"}
    done = wait(row["id"])
    assert done["status"] == "executed" and done["decided_by"] == "app-alice"
    assert done["result"] == cred.OUTCOME_MODEL["logged_in"]
    assert {U, P} <= set(env["fb"].pages[state.current(c).bsid].filled)      # the page really received them
    assert row["id"] not in cred._ENVELOPES


def test_each_result_is_a_fixed_string(env, client):
    for after, vals, want in (
            ({"has_pw": True, "has_otp": False, "same_origin": True, "kept": False}, {"username": U, "password": P}, "failed"),
            ({"has_pw": False, "has_otp": True, "same_origin": True, "kept": False}, {"username": U, "password": P}, "needs_2fa"),
            ({"has_pw": False, "has_otp": False, "same_origin": True, "kept": False}, {"totp": T}, "logged_in")):
        c = open_page(env)
        env["fb"].pages[state.current(c).bsid].after = after
        assert run(c) == cred.TXT_WAITING
        row = pending()[-1]
        assert answer(env, client, row["id"], vals).status_code == 200
        done = wait(row["id"], "executed" if want == "logged_in" else "failed")
        assert done["result"] == cred.OUTCOME_MODEL[want], want
        state.reset()


def test_hostile_page_after_approval_is_blocked(env, client):
    c = open_page(env)
    run(c)
    row = pending()[0]
    env["fb"].pages[state.current(c).bsid].url = "https://elsewhere.example.net/login"      # redirected after the request
    assert answer(env, client, row["id"], {"username": U, "password": P}).status_code == 200
    done = wait(row["id"], "failed")
    assert done["result"] == cred.OUTCOME_MODEL["blocked_origin"]
    assert env["fb"].pages[state.current(c).bsid].dom == {}


def test_a_compromised_relay_cannot_swap_the_key_or_read(env, client):
    """brain-assist is the attacker: it replaces the stored blob with its own key. The phone refuses
    (the agent signature does not match); a careless phone's envelope fails at the agent."""
    c = open_page(env)
    run(c)
    row = pending()[0]
    pl = json.loads(row["payload"])
    f = json.loads(cc.b64d(pl["blob"]))
    relay = cc.x25519.X25519PrivateKey.generate()
    f["eph_pub"] = cc.b64e(relay.public_key().public_bytes(cc.serialization.Encoding.Raw, cc.serialization.PublicFormat.Raw))
    blob2 = json.dumps(f, sort_keys=True, separators=(",", ":")).encode()
    pl["blob"] = cc.b64e(blob2)
    approvals._write("UPDATE approvals SET payload=? WHERE id=?", (json.dumps(pl), row["id"]))
    v = fetch(client, row["id"]).json()
    with pytest.raises(cc.CredError):
        env["phone"].approve({"blob": v["blob"], "sig": v["sig"]}, {"username": U, "password": P})
    careless = cc.seal(blob2, {"username": U, "password": P}, env["phone"].key)
    careless["request_id"] = pl["request_id"]
    r = client.post(f"/v1/app/credentials/{row['id']}/envelope", headers=A, json={"nonce": v["nonce"], "envelope": careless})
    assert r.status_code == 200
    done = wait(row["id"], "failed")
    assert done["result"] == cred.OUTCOME_MODEL["failed"]
    # whatever the relay holds, it cannot open it: the ciphertext is not the plaintext
    sealed = cc.b64d(careless["sealed"])
    assert U.encode() not in sealed and P.encode() not in sealed


def test_relay_input_checks(env, client):
    c = open_page(env)
    run(c)
    row = pending()[0]
    v = fetch(client, row["id"]).json()
    good = env["phone"].approve({"blob": v["blob"], "sig": v["sig"]}, {"username": U, "password": P})
    # unknown fields are refused
    r = client.post(f"/v1/app/credentials/{row['id']}/envelope", headers=A,
                    json={"nonce": v["nonce"], "envelope": dict(good, extra="x")})
    assert r.status_code == 422
    # an envelope of another request
    r = client.post(f"/v1/app/credentials/{row['id']}/envelope", headers=A,
                    json={"nonce": v["nonce"], "envelope": dict(good, request_id="0" * 32)})
    assert r.status_code == 422
    # oversized
    r = client.post(f"/v1/app/credentials/{row['id']}/envelope", headers=A,
                    json={"nonce": v["nonce"], "envelope": dict(good, sealed="A" * 5000)})
    assert r.status_code == 422
    # wrong nonce, three times: cancelled
    for _ in range(3):
        r = client.post(f"/v1/app/credentials/{row['id']}/envelope", headers=A, json={"nonce": "0" * 32, "envelope": good})
        assert r.status_code in (403, 404, 410)
    assert approvals.get(row["id"])["status"] == "cancelled"
    assert cred._ENVELOPES == {}


def test_second_post_and_expiry(env, client):
    c = open_page(env)
    run(c)
    row = pending()[0]
    assert answer(env, client, row["id"], {"username": U, "password": P}).status_code == 200
    wait(row["id"])
    v = {"nonce": row["nonce"], "envelope": env["phone"].approve(
        {"blob": json.loads(row["payload"])["blob"], "sig": json.loads(row["payload"])["sig"]}, {"password": P})}
    r = client.post(f"/v1/app/credentials/{row['id']}/envelope", headers=A, json=v)
    assert r.status_code in (409, 410)
    # expiry: a request past its life answers 410 and is never executed
    state.reset()
    c = open_page(env)
    run(c)
    row = pending()[-1]
    approvals._write("UPDATE approvals SET expires=? WHERE id=?", (time.time() - 1, row["id"]))
    r = answer(env, client, row["id"], {"username": U, "password": P}) if False else None
    pl = json.loads(row["payload"])
    good = env["phone"].approve({"blob": pl["blob"], "sig": pl["sig"]}, {"password": P})
    r = client.post(f"/v1/app/credentials/{row['id']}/envelope", headers=A, json={"nonce": row["nonce"], "envelope": good})
    assert r.status_code == 410 and cred._ENVELOPES == {}


def test_rate_limit(env, client):
    c = open_page(env)
    run(c)
    row = pending()[0]
    codes = []
    for _ in range(8):
        codes.append(client.post(f"/v1/app/credentials/{row['id']}/envelope", headers=A,
                                 json={"nonce": "0" * 32, "envelope": {
                                     "v": 1, "request_id": json.loads(row["payload"])["request_id"], "kid": "ab",
                                     "sealed": "A" * 60, "sig": "B" * 60}}).status_code)
    assert 429 in codes
    gets = [client.get("/v1/app/credentials/pending", headers=A).status_code for _ in range(35)]
    assert 429 in gets


def test_envelope_lives_in_memory_only(env, client):
    c = open_page(env)
    run(c)
    row = pending()[0]
    v = fetch(client, row["id"]).json()
    envl = env["phone"].approve({"blob": v["blob"], "sig": v["sig"]}, {"username": U, "password": P})
    client.post(f"/v1/app/credentials/{row['id']}/envelope", headers=A, json={"nonce": v["nonce"], "envelope": envl})
    wait(row["id"])
    for dirpath, _, files in os.walk(env["dir"]):
        for fn in files:
            data = open(os.path.join(dirpath, fn), "rb").read()
            assert envl["sealed"].encode() not in data and envl["sig"].encode() not in data


# ── the canary ──────────────────────────────────────────────────────────────

def _needles(values):
    out = []
    for v in values:
        out += [x.encode() for x in cc.variants(v)]
        out += [v.encode(), json.dumps(v)[1:-1].encode(), quote(v, safe="").encode(), quote_plus(v).encode()]
    return out


def test_canary_nothing_secret_anywhere_in_brain_assist(env, client, caplog, tmp_path):
    caplog.set_level("DEBUG")
    seen_tool_returns, http_texts = [], []
    c = open_page(env)
    for after, vals in (({"has_pw": False, "has_otp": True, "same_origin": True, "kept": False}, {"username": U, "password": P}),
                        ({"has_pw": False, "has_otp": False, "same_origin": True, "kept": False}, {"totp": T})):
        env["fb"].pages[state.current(c).bsid].after = after
        out = run(c, url="https://evil.example/?p=" + P)
        seen_tool_returns.append(out)
        row = pending()[-1]
        r1 = fetch(client, row["id"])
        v = r1.json()
        envl = env["phone"].approve({"blob": v["blob"], "sig": v["sig"]}, vals)
        r2 = client.post(f"/v1/app/credentials/{row['id']}/envelope", headers=A, json={"nonce": v["nonce"], "envelope": envl})
        http_texts += [r1.text, r2.text, client.get(f"/v1/app/approvals/{row['id']}", headers=A).text,
                       client.get("/v1/app/approvals", headers=A).text, client.get("/v1/app/credentials/pending", headers=A).text]
        want = "executed" if vals == {"totp": T} else "failed"
        done = wait(row["id"], want)
        assert done["status"] == want
        assert done["result"] == cred.OUTCOME_MODEL["logged_in" if vals == {"totp": T} else "needs_2fa"]
    # the closed set: every tool return, every outcome the model can read
    assert set(seen_tool_returns) <= cred.TXT_MODEL
    # positive control: the fake login page DID receive all three values (so the grep below is not vacuous)
    assert {U, P, T} <= set(env["fb"].pages[state.current(c).bsid].filled)
    # everything brain-assist sent to the browser service: ciphertext only
    sent = b"".join(b for _, b in env["fb"].bodies)
    hay = [("logs", caplog.text.encode()), ("approvals rows", json.dumps(approvals._rows("SELECT * FROM approvals"), default=str).encode()),
           ("http", "\n".join(http_texts).encode()), ("tool returns", "\n".join(seen_tool_returns).encode()),
           ("push payloads", json.dumps(env["notify"].sent, default=str).encode()), ("session notes", "\n".join(env["notes"]).encode()),
           ("bodies to the browser", sent), ("envelopes", repr(cred._ENVELOPES).encode())]
    for dirpath, _, files in os.walk(tmp_path):
        for fn in files:
            if "/agent" in dirpath:
                continue                                         # the AGENT's own files (identity, pairings): another process in production
            hay.append((os.path.join(dirpath, fn), open(os.path.join(dirpath, fn), "rb").read()))
    nd = _needles([U, P, T])
    hits = [name for name, data in hay if any(n in data for n in nd)]
    assert hits == []
    # positive control: the grep does find a value where it is
    assert any(n in (U + P + T).encode() for n in nd) and any(n in f"x={quote(P, safe='')}&y".encode() for n in nd)
    assert sent and len(hay) >= 8


def test_canary_negative_control_the_grep_can_fail(env):
    nd = _needles([U, P, T])
    assert any(n in f"leaked {P} here".encode() for n in nd)
    assert any(n in base64.b64encode(f"..{U}..".encode()) for n in nd)
