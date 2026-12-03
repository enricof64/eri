# SPDX-License-Identifier: AGPL-3.0-only
"""The agent's service (SPEC §232) against a FAKE page: every refusal, no browser."""
import asyncio
import json
import time

import pytest

from browser_agent import credcrypto as cc
from browser_agent import credential_refclient as ref
from browser_agent import credentials as cr

ORIGIN = "https://login.example.org"


class Clock:
    t = time.time()

    def __call__(self):
        return self.t


class FakePage(cr.Driver):
    """A page the service can fill: records what it was asked to type (the DOM)."""

    def __init__(self, url=ORIGIN + "/login", **kw):
        self._url = url
        self.navs = []
        self.payment = False
        self.user = False
        self.gate = {"ok": True}
        self.dom = {}
        self.page_ref = object()
        self.after = {"has_pw": False, "has_otp": False, "same_origin": True, "kept": False}
        self.submitted = 0
        self.cleared = 0
        self.fill_ok = True
        self.__dict__.update(kw)

    @property
    def holder_is_user(self):
        return self.user

    async def top_url(self): return self._url
    async def has_payment(self): return self.payment
    def mark(self): return len(self.navs)
    def urls_since(self, mark): return list(self.navs[mark:])
    async def probe(self, want): return self.gate
    async def fill(self, name, value):
        self.dom[name] = value
        return self.fill_ok
    async def submit(self, name): self.submitted += 1
    async def observe(self): return dict(self.after)
    async def clear(self):
        self.cleared += 1
        self.dom.clear()


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("CREDENTIAL_HANDOFF", "1")
    d = str(tmp_path)
    ph = ref.Phone()
    cc.pair_finish(d, ph.pair(cc.pair_start(d, "alice")))
    clock = Clock()
    clock.t = time.time()
    svc = cr.CredentialService(d, allowlist=[ORIGIN], clock=clock)
    return svc, ph, clock, d


def run(coro):
    return asyncio.run(coro)


def go(svc, ph, page, values, owner="alice", sid="s1", tamper=None):
    req = run(svc.request(page, owner, sid))
    assert "request_id" in req, req
    env = ph.approve(req, values, now=svc.clock())
    if tamper:
        tamper(env)
    return req, env, run(svc.fill(page, owner, sid, env))


VALS = {"username": "u-canary", "password": "p-canary"}


def test_happy_path_one_atomic_fill(world):
    svc, ph, _, _ = world
    page = FakePage()
    seen = {}

    async def sub(name):
        seen.update(page.dom)
    page.submit = sub
    req, env, res = go(svc, ph, page, VALS)
    assert res == "logged_in" and seen == VALS and page.cleared == 1 and svc._pending == {}


def test_flag_off_means_nothing_happens(world, monkeypatch):
    svc, ph, _, _ = world
    monkeypatch.setenv("CREDENTIAL_HANDOFF", "0")
    with pytest.raises(cc.CredError):
        run(svc.request(FakePage(), "alice", "s1"))
    assert run(svc.fill(FakePage(), "alice", "s1", {})) == "failed"


@pytest.mark.parametrize("url", ["https://other.example.org/", "https://login.example.org.evil.test/",
                                 "https://login.example.org:8443/", "http://login.example.org/",
                                 "https://bank.example.org/", "about:blank"])
def test_request_refuses_what_is_not_allowlisted(world, url):
    svc, ph, _, _ = world
    assert run(svc.request(FakePage(url=url), "alice", "s1")) == {"result": "blocked_origin"}
    assert svc._pending == {}


def test_request_refuses_payment_pages_and_a_taken_over_browser(world):
    svc, ph, _, _ = world
    assert run(svc.request(FakePage(payment=True), "alice", "s1")) == {"result": "blocked_origin"}
    assert run(svc.request(FakePage(user=True), "alice", "s1")) == {"result": "blocked_origin"}


def test_sensitive_host_overrides_the_allowlist(tmp_path, monkeypatch):
    monkeypatch.setenv("CREDENTIAL_HANDOFF", "1")
    monkeypatch.setenv("CREDENTIAL_ALLOWED_ORIGINS", "mybank.example.org,accounts.example.org")
    svc = cr.CredentialService(str(tmp_path))
    assert svc.allowlist == ["https://accounts.example.org"]
    svc2 = cr.CredentialService(str(tmp_path), allowlist=["https://mybank.example.org"])
    assert run(svc2.request(FakePage(url="https://mybank.example.org/"), "alice", "s")) == {"result": "blocked_origin"}


def test_default_allowlist_is_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("CREDENTIAL_HANDOFF", "1")
    monkeypatch.delenv("CREDENTIAL_ALLOWED_ORIGINS", raising=False)
    assert cr.CredentialService(str(tmp_path)).allowlist == []


def test_replay_and_second_use(world):
    svc, ph, _, _ = world
    page = FakePage()
    req, env, res = go(svc, ph, page, VALS)
    assert res == "logged_in"
    page2 = FakePage()
    assert run(svc.fill(page2, "alice", "s1", env)) == "failed" and page2.dom == {}


def test_expired(world):
    svc, ph, clock, _ = world
    page = FakePage()
    req = run(svc.request(page, "alice", "s1"))
    env = ph.approve(req, VALS, now=clock())
    clock.t += cc.MAX_TTL_S + 1
    assert run(svc.fill(page, "alice", "s1", env)) == "failed" and page.dom == {}


def test_envelope_for_another_request_or_session_or_owner(world):
    svc, ph, _, d = world
    a, b = FakePage(), FakePage()
    ra = run(svc.request(a, "alice", "s1"))
    rb = run(svc.request(b, "alice", "s2"))
    env_a = ph.approve(ra, VALS)
    # alice's s1 envelope on s2: refused and NOT consumed
    assert run(svc.fill(b, "alice", "s2", env_a)) == "failed" and ra["request_id"] in svc._pending
    # same request id, another owner
    assert run(svc.fill(a, "bob", "s1", env_a)) == "failed" and ra["request_id"] in svc._pending
    # an envelope signed for request B but carrying A's id
    env_b = ph.approve(rb, VALS)
    forged = dict(env_b, request_id=ra["request_id"])
    assert run(svc.fill(a, "alice", "s1", forged)) == "failed" and a.dom == {}
    assert ra["request_id"] not in svc._pending            # a bad attempt burns the request
    assert run(svc.fill(b, "alice", "s2", env_b)) == "logged_in"


def test_signature_and_ciphertext_tampering(world):
    svc, ph, _, _ = world
    for t in (lambda e: e.update(sealed=e["sealed"][:-3] + "AAA"), lambda e: e.update(sig=e["sig"][:-3] + "AAA"),
              lambda e: e.update(kid="0" * 16), lambda e: e.update(extra="x"), lambda e: e.update(v=2)):
        page = FakePage()
        _, _, res = go(svc, ph, page, VALS, tamper=t)
        assert res == "failed" and page.dom == {}


def test_unpaired_and_other_owner_device(world):
    svc, ph, _, d = world
    stranger = ref.Phone()
    stranger.agent_pub, stranger.agent_kid = ph.agent_pub, ph.agent_kid
    page = FakePage()
    _, _, res = go(svc, stranger, page, VALS)
    assert res == "failed" and page.dom == {}
    # bob's paired device cannot answer alice's request
    bob = ref.Phone()
    cc.pair_finish(d, bob.pair(cc.pair_start(d, "bob")))
    _, _, res = go(svc, bob, page, VALS)
    assert res == "failed"


def test_relay_swaps_the_ephemeral_key(world):
    svc, ph, _, _ = world
    page = FakePage()
    req = run(svc.request(page, "alice", "s1"))
    f = json.loads(cc.b64d(req["blob"]))
    relay = cc.x25519.X25519PrivateKey.generate()
    f["eph_pub"] = cc.b64e(relay.public_key().public_bytes(cc.serialization.Encoding.Raw, cc.serialization.PublicFormat.Raw))
    blob2 = json.dumps(f, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(cc.CredError):
        ph.approve({"blob": cc.b64e(blob2), "sig": req["sig"]}, VALS)       # the device refuses
    careless = cc.seal(blob2, VALS, ph.key)                                 # a device that did not check
    careless["request_id"] = req["request_id"]
    assert run(svc.fill(page, "alice", "s1", careless)) == "failed" and page.dom == {}


def test_page_moves_after_approval(world):
    svc, ph, _, _ = world
    page = FakePage()
    req = run(svc.request(page, "alice", "s1"))
    env = ph.approve(req, VALS)
    page._url = "https://elsewhere.example.net/"
    assert run(svc.fill(page, "alice", "s1", env)) == "blocked_origin" and page.dom == {}
    # away and back
    page = FakePage()
    req = run(svc.request(page, "alice", "s1"))
    env = ph.approve(req, VALS)
    page.navs += ["https://elsewhere.example.net/", ORIGIN + "/login"]
    assert run(svc.fill(page, "alice", "s1", env)) == "blocked_origin" and page.dom == {}
    # the tab itself changed
    page = FakePage()
    req = run(svc.request(page, "alice", "s1"))
    env = ph.approve(req, VALS)
    page.urls_since = lambda m: None
    assert run(svc.fill(page, "alice", "s1", env)) == "blocked_origin"
    # the person took the browser over
    page = FakePage()
    req = run(svc.request(page, "alice", "s1"))
    env = ph.approve(req, VALS)
    page.user = True
    assert run(svc.fill(page, "alice", "s1", env)) == "blocked_origin" and page.dom == {}


def test_page_gate_refusals_type_nothing(world):
    svc, ph, _, _ = world
    for gate, want in (({"ok": False, "reason": "form"}, "blocked_origin"), ({"ok": False, "reason": "hidden"}, "failed"),
                       ({"ok": False, "reason": "password_field"}, "failed")):
        page = FakePage(gate=gate)
        _, _, res = go(svc, ph, page, VALS)
        assert res == want and page.dom == {} and page.submitted == 0
    page = FakePage()
    req = run(svc.request(page, "alice", "s1"))
    env = ph.approve(req, VALS)
    page.payment = True
    assert run(svc.fill(page, "alice", "s1", env)) == "blocked_origin" and page.dom == {}


@pytest.mark.parametrize("after,vals,want", [
    ({"has_pw": False, "has_otp": False, "same_origin": True, "kept": False}, VALS, "logged_in"),
    ({"has_pw": True, "has_otp": False, "same_origin": True, "kept": False}, VALS, "failed"),
    ({"has_pw": False, "has_otp": True, "same_origin": True, "kept": False}, VALS, "needs_2fa"),
    ({"has_pw": True, "has_otp": False, "same_origin": True, "kept": False}, {"username": "u-canary"}, "needs_2fa"),
    ({"has_pw": False, "has_otp": False, "same_origin": False, "kept": False}, VALS, "failed"),
    ({"has_pw": False, "has_otp": False, "same_origin": True, "kept": True}, VALS, "failed"),
])
def test_result_classification(world, after, vals, want):
    svc, ph, _, _ = world
    page = FakePage(after=after)
    _, _, res = go(svc, ph, page, vals)
    assert res == want and res in cc.RESULTS and page.cleared >= 1


def test_a_driver_that_explodes_is_a_fixed_failure(world, caplog):
    svc, ph, _, _ = world
    page = FakePage()

    async def boom(name):
        raise RuntimeError("driver says " + VALS["password"])
    page.submit = boom
    cr.install_log_scrub()
    with caplog.at_level("DEBUG"):
        _, _, res = go(svc, ph, page, VALS)
    assert res == "failed" and page.cleared >= 1
    assert VALS["password"] not in caplog.text


def test_unfillable_field_clears_and_fails(world):
    svc, ph, _, _ = world
    page = FakePage(fill_ok=False)
    _, _, res = go(svc, ph, page, VALS)
    assert res == "failed" and page.cleared >= 1 and page.submitted == 0


def test_rate_limit_and_one_live_request_per_page(world):
    svc, ph, _, _ = world
    svc.limits = cr.Limits(per_owner=2)
    page = FakePage()
    r1 = run(svc.request(page, "alice", "s1"))
    r2 = run(svc.request(page, "alice", "s1"))
    assert r1["request_id"] not in svc._pending and r2["request_id"] in svc._pending
    with pytest.raises(cc.CredError):
        run(svc.request(page, "alice", "s1"))


def test_ephemeral_key_is_wiped_after_use_and_expiry(world):
    svc, ph, clock, _ = world
    page = FakePage()
    req = run(svc.request(page, "alice", "s1"))
    keep = svc._pending[req["request_id"]].eph
    assert any(keep)
    run(svc.fill(page, "alice", "s1", ph.approve(req, VALS)))
    assert not any(keep)
    req = run(svc.request(page, "alice", "s1"))
    keep = svc._pending[req["request_id"]].eph
    clock.t += 500
    svc._sweep()
    assert not any(keep) and svc._pending == {}


def test_scrubber_covers_every_shape_and_closes_with_the_session():
    s = cr.Secrets()
    s.add("a", ["hunter2-canary"])
    import base64
    from urllib.parse import quote
    for text in ("hunter2-canary", json.dumps({"x": "hunter2-canary"}), quote("hunter2-canary"),
                 "q=" + base64.b64encode(b"..hunter2-canary..").decode()):
        assert s.contains(text) and not s.contains(s.scrub(text))
    s.drop("a")
    assert not s.active() and s.scrub("hunter2-canary") == "hunter2-canary"


def test_log_scrubber_keeps_uvicorn_shape_and_hides_values(caplog):
    import logging
    cr.install_log_scrub()
    cr.SECRETS.add("t", ["leak-canary-xyz"])
    try:
        with caplog.at_level("DEBUG"):
            logging.getLogger("x").warning("failed with %s and %s", "leak-canary-xyz", 5)
            try:
                raise ValueError("leak-canary-xyz")
            except ValueError:
                logging.getLogger("x").exception("boom")
        assert "leak-canary-xyz" not in caplog.text and "[redacted]" in caplog.text
        rec = logging.getLogger("y").makeRecord("y", 20, "f", 1, '%s - "%s" %d', ("c", "GET", 200), None)
        assert isinstance(rec.args, tuple) and len(rec.args) == 3
    finally:
        cr.SECRETS.drop("t")


# ── the review's gaps D1-D4 (docs/security/2026-11-16-review-of-the-day.md) ──────────────────

def test_d1_card_carries_the_page_and_the_form_is_pinned(world):
    svc, ph, _, _ = world
    page = FakePage(url=ORIGIN + "/account/login?next=/x#f")
    page.fp = "A"
    page.form_state = lambda: _co({"fp": page.fp})
    req = run(svc.request(page, "alice", "s1"))
    assert req["page"] == ORIGIN + "/account/login"                       # path, no query, no fragment
    fields = ph.inspect(req)
    assert fields["page"] == req["page"] and fields["form_fp"] == "A"
    env = ph.approve(req, VALS)
    page.fp = "B"                                                          # a field was added after the approval
    assert run(svc.fill(page, "alice", "s1", env)) == "blocked_origin" and page.dom == {}


def _co(v):
    async def f():
        return v
    return f()


def test_d1_no_form_no_request(world):
    svc, ph, _, _ = world
    page = FakePage()
    page.form_state = lambda: _co({"fp": ""})
    assert run(svc.request(page, "alice", "s1")) == {"result": "blocked_origin"}


def test_d1_owner_can_pin_the_path(world):
    svc, ph, _, _ = world
    svc.allow_paths = {ORIGIN: ["/login"]}
    assert "request_id" in run(svc.request(FakePage(url=ORIGIN + "/login"), "alice", "s1"))
    assert run(svc.request(FakePage(url=ORIGIN + "/profile/comment"), "alice", "s1")) == {"result": "blocked_origin"}
    assert cc.parse_allow_paths("https://a.example.org/login, b.example.org, https://c.example.org/") == {
        "https://a.example.org": ["/login"]}


def test_d1_page_path_moved_after_approval(world):
    svc, ph, _, _ = world
    page = FakePage(url=ORIGIN + "/login")
    req = run(svc.request(page, "alice", "s1"))
    env = ph.approve(req, VALS)
    page._url = ORIGIN + "/profile/edit"                                  # same origin, other page
    assert run(svc.fill(page, "alice", "s1", env)) == "blocked_origin" and page.dom == {}


def test_d2_target_moved_before_submit(world):
    svc, ph, _, _ = world
    page = FakePage()
    page.recheck_submit = lambda: _co(False)
    _, _, res = go(svc, ph, page, VALS)
    assert res == "blocked_origin" and page.submitted == 0 and page.cleared >= 1


def test_d2_a_refused_request_during_submit_is_blocked(world):
    svc, ph, _, _ = world
    page = FakePage()
    state = {"on": False}

    async def start(origin): state["on"] = True
    async def stop():
        state["on"] = False
        return True
    page.guard_start, page.guard_stop = start, stop
    _, _, res = go(svc, ph, page, VALS)
    assert res == "blocked_origin" and state["on"] is False


def test_d4_signature_names_origin_page_and_request_explicitly(world):
    svc, ph, _, d = world
    ident = cc.load_identity(d)
    f1, b1, _, _ = cc.new_request(ident, ORIGIN, page=ORIGIN + "/login", form_fp="x")
    f2, b2, _, _ = cc.new_request(ident, "https://other.example.org", page="https://other.example.org/login", form_fp="x")
    sealed = b"s" * 80
    m1 = cc.envelope_message(b1, sealed)
    assert cc._lp(ORIGIN) in m1 and cc._lp(ORIGIN + "/login") in m1 and cc._lp(f1["request_id"]) in m1
    assert m1 != cc.envelope_message(b2, sealed)
    assert cc.hpke_info(b1) != cc.hpke_info(b2) and cc._lp(ORIGIN + "/login") in cc.hpke_info(b1)


def test_d3_the_allowlist_is_the_agents_own(world, monkeypatch):
    """brain-assist has no way to add a site: the list is read from the agent's environment only and a
    request names nothing."""
    svc, ph, _, _ = world
    assert run(svc.request(FakePage(url="https://steered.example.net/login"), "alice", "s1")) == {"result": "blocked_origin"}
    import inspect
    assert "allowlist" not in inspect.signature(svc.request).parameters


# ── V4-H1: the guard covers the typing, and a GET is no free pass ───────────

def test_v4h1_guard_goes_up_before_the_first_character(world):
    svc, ph, _, _ = world
    page = FakePage()
    log = []
    async def start(origin): log.append("guard_start")
    async def stop():
        log.append("guard_stop")
        return False
    async def fill(name, value):
        log.append("fill:" + name)
        return True
    async def phase(p): log.append("phase:" + p)
    page.guard_start, page.guard_stop, page.fill, page.guard_phase = start, stop, fill, phase
    go(svc, ph, page, VALS)
    assert log[0] == "guard_start" and log.index("guard_start") < log.index("fill:username")
    assert log.index("phase:submit") > log.index("fill:password") and log[-1] == "guard_stop"


def test_v4h1_guard_is_dropped_on_an_early_return(world):
    svc, ph, _, _ = world
    page = FakePage(fill_ok=False)
    st = {"up": 0, "down": 0}
    async def start(origin): st["up"] += 1
    async def stop():
        st["down"] += 1
        return False
    page.guard_start, page.guard_stop = start, stop
    go(svc, ph, page, VALS)
    assert st == {"up": 1, "down": 1}


@pytest.mark.parametrize("method,url,rtype,phase,leaks,want", [
    ("GET", "https://evil.example/c?p=abc", "Image", "fill", False, "block"),       # the beacon
    ("GET", "https://evil.example/c", "Script", "submit", False, "block"),
    ("GET", "https://evil.example/c", "Fetch", "fill", False, "block"),
    ("GET", "https://evil.example/c", "Document", "fill", False, "block"),          # location= while typing
    ("GET", "https://idp.example/sso", "Document", "submit", False, "ok"),          # the redirect a login follows
    ("GET", "https://idp.example/sso?p=secret", "Document", "submit", True, "violation"),
    ("GET", "https://site.example/app.js", "Script", "fill", False, "ok"),          # same origin
    ("POST", "https://evil.example/c", "Fetch", "fill", False, "violation"),
    ("POST", "https://site.example/log", "Fetch", "fill", False, "block"),          # same origin telemetry: quiet
    ("POST", "https://site.example/log", "Fetch", "submit", False, "violation"),
    ("POST", "https://site.example/login", "Document", "submit", False, "ok"),      # the form's own target
    ("GET", "data:text/plain,hi", "Image", "fill", False, "ok"),
])
def test_v4h1_decide_login_request(method, url, rtype, phase, leaks, want):
    assert cr.decide_login_request(method, url, "https://site.example", "https://site.example/login",
                                   rtype, phase, leaks) == want


def test_v4h1_pwdriver_guard_blocks_a_get_beacon_during_fill():
    """The real PwDriver over a fake CDP session: the paused handler fails the cross-origin GET."""
    sent, handlers = [], {}

    class Cdp:
        def on(self, ev, fn): handlers[ev] = fn
        async def send(self, m, p=None): sent.append((m, p))
        async def detach(self): pass

    class Ctx:
        async def new_cdp_session(self, page): return Cdp()

    class Page:
        url = "https://site.example/login"
        context = Ctx()

    class S:
        page = Page()
        attr = "x"
        id = "sid1"
        holder = "agent"
        nav_log = []

    d = cr.PwDriver(S(), None)
    d.target = "https://site.example/login"

    async def scenario():
        await d.guard_start("https://site.example")
        for rid, method, url, rt in [("1", "GET", "https://evil.example/?p=1", "Image"),
                                     ("2", "GET", "https://site.example/a.css", "Stylesheet")]:
            handlers["Fetch.requestPaused"]({"requestId": rid, "resourceType": rt,
                                             "request": {"method": method, "url": url}})
        await asyncio.sleep(0.05)
        return await d.guard_stop()

    viol = asyncio.run(scenario())
    calls = {p["requestId"]: m for m, p in sent if p and "requestId" in p}
    assert calls == {"1": "Fetch.failRequest", "2": "Fetch.continueRequest"} and viol is False
