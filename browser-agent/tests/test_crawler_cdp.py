# SPDX-License-Identifier: MPL-2.0
"""The external-crawler CDP endpoint (SPEC §953) without Chromium: the flag, the startup refusals,
the CDP allowlist, target/context ownership, the token, the egress relay over local sockets, the
idle stop. The real-browser scenario is `python -m browser_agent.crawler_selftest` (image smoke)."""
import asyncio
import base64
import json
import socket
import time

import pytest

from browser_agent import crawler_cdp as cc
from browser_agent.crawler_cdp import Client, Config, Front, Refused, check, filter_event, url_allowed

TOKEN = "t" * 40


def _no_owner(_tid):
    return None


def _client(**kw):
    c = Client(1)
    c.contexts.update(kw.get("contexts", ()))
    c.targets.update(kw.get("targets", ()))
    c.implicit_ctx = kw.get("implicit", "")
    return c


def _msg(method, params=None, session=None, mid=1):
    m = {"id": mid, "method": method, "params": params or {}}
    if session:
        m["sessionId"] = session
    return m


# ── flag and refusals ────────────────────────────────────────────────────────────────────

def test_flag_off_by_default():
    assert not cc.enabled({})
    assert not cc.enabled({"BROWSER_CRAWLER_CDP": "0"})
    assert cc.enabled({"BROWSER_CRAWLER_CDP": "1"})


def test_main_with_flag_off_binds_nothing(monkeypatch):
    monkeypatch.delenv("BROWSER_CRAWLER_CDP", raising=False)
    started = []
    monkeypatch.setattr(cc.Front, "start", lambda self: started.append(1))
    assert asyncio.run(cc._main()) == 0
    assert started == []


def _ok_env(**extra):
    env = {"BROWSER_CRAWLER_CDP": "1", "BROWSER_CRAWLER_CDP_TOKEN": TOKEN,
           "BROWSER_PROXY": "http://browser-egress:3128", "BROWSER_PROXY_SECRET": "s"}
    env.update(extra)
    return env


def test_refusals_clean(tmp_path):
    assert cc.refusals(_ok_env(BROWSER_PROFILES_DIR=str(tmp_path / "none")), data_dir=str(tmp_path)) == []


@pytest.mark.parametrize("extra,needle", [
    ({"BROWSER_CRAWLER_CDP_TOKEN": ""}, "TOKEN"),
    ({"BROWSER_CRAWLER_CDP_TOKEN": "short"}, "TOKEN"),
    ({"BROWSER_PROXY": ""}, "BROWSER_PROXY"),
    ({"BROWSER_PROXY": "socks5://x:1"}, "http://host:port"),
    ({"BROWSER_PROFILE_KEY": "k" * 64}, "BROWSER_PROFILE_KEY"),
    ({"BROWSER_PROFILE_KEY_FILE": "/run/secrets/k"}, "BROWSER_PROFILE_KEY_FILE"),
    ({"BROWSER_AGENT_TOKEN": "x"}, "BROWSER_AGENT_TOKEN"),
    ({"CREDENTIAL_HANDOFF": "1"}, "CREDENTIAL_HANDOFF"),
])
def test_refusals(tmp_path, extra, needle):
    env = _ok_env(BROWSER_PROFILES_DIR=str(tmp_path / "none"), **extra)
    out = cc.refusals(env, data_dir=str(tmp_path))
    assert out and any(needle in r for r in out)


def test_refuses_a_non_empty_profiles_dir(tmp_path):
    prof = tmp_path / "profiles"
    prof.mkdir()
    (prof / "alice").mkdir()
    out = cc.refusals(_ok_env(BROWSER_PROFILES_DIR=str(prof)), data_dir=str(tmp_path))
    assert any("saved-logins" in r for r in out)


def test_main_refuses_misconfiguration(monkeypatch):
    for k in list(_ok_env()):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BROWSER_CRAWLER_CDP", "1")
    assert asyncio.run(cc._main()) == 2


def test_config_from_env():
    cfg = Config.from_env(_ok_env(BROWSER_CRAWLER_IDLE_S="1", BROWSER_CRAWLER_MAX_PAGES="3"))
    assert cfg.token == TOKEN and cfg.proxy_url.startswith("http://") and cfg.port == 9222
    assert cfg.idle_s == 5                       # floor
    assert cfg.max_pages == 3


# ── the CDP policy ───────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url,ok", [
    ("https://example.org/a?b=c", True), ("http://example.org", True), ("about:blank", True), ("", True),
    ("data:text/html,hi", True), ("file:///etc/passwd", False), ("chrome://version", False),
    ("devtools://devtools/x", False), ("view-source:https://example.org", False), ("javascript:alert(1)", False),
    ("about:config", False), ("http:///nohost", False), ("FILE:///x", False), ("chrome-extension://abc/x", False),
])
def test_url_allowed(url, ok):
    assert url_allowed(url) is ok


@pytest.mark.parametrize("method,params,session", [
    ("Browser.close", {}, None),
    ("Browser.grantPermissions", {}, None),
    ("Browser.setDownloadBehavior", {"behavior": "allow", "downloadPath": "/tmp"}, None),
    ("Page.setDownloadBehavior", {"behavior": "allowAndName"}, "s1"),
    ("Storage.getCookies", {}, None),
    ("IO.read", {"handle": "1"}, "s1"),
    ("SystemInfo.getInfo", {}, None),
    ("Tracing.start", {}, None),
    ("Extensions.loadUnpacked", {"path": "/tmp"}, None),
    ("DOM.setFileInputFiles", {"files": ["/etc/passwd"]}, "s1"),
    ("Input.dispatchDragEvent", {"type": "drop", "data": {"files": ["/etc/passwd"]}}, "s1"),
    ("Network.loadNetworkResource", {"url": "file:///etc/passwd"}, "s1"),
    ("Network.getAllCookies", {}, "s1"),
    ("Security.setIgnoreCertificateErrors", {"ignore": True}, None),
    ("Target.getTargets", {}, None),
    ("Target.attachToBrowserTarget", {}, None),
    ("Target.exposeDevToolsProtocol", {"targetId": "t1"}, None),
    ("Target.sendMessageToTarget", {"message": "{}"}, None),
    ("Target.setAutoAttach", {"autoAttach": True, "flatten": True}, None),     # browser scope: every target
    ("Runtime.evaluate", {"expression": "1"}, None),                           # page methods need a session
    ("Page.navigate", {"url": "file:///etc/passwd"}, "s1"),
    ("Page.navigate", {"url": "chrome://settings"}, "s1"),
    ("Fetch.continueRequest", {"requestId": "1", "url": "file:///etc/passwd"}, "s1"),
])
def test_refused_methods(method, params, session):
    with pytest.raises(Refused):
        check(_msg(method, params, session), _client(), _no_owner)


@pytest.mark.parametrize("method,params", [
    ("Page.navigate", {"url": "https://example.org/"}), ("Runtime.evaluate", {"expression": "1"}),
    ("Network.enable", {}), ("Network.getResponseBody", {"requestId": "1"}), ("Fetch.enable", {}),
    ("Emulation.setDeviceMetricsOverride", {}), ("Page.captureScreenshot", {}), ("DOM.getDocument", {}),
    ("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True}),
    ("Page.setDownloadBehavior", {"behavior": "deny"}), ("Browser.getVersion", {}),
])
def test_allowed_page_methods(method, params):
    out = check(_msg(method, params, "s1"), _client(), _no_owner)
    assert out["method"] == method


def test_create_context_forces_dispose_and_rejects_proxy():
    out = check(_msg("Target.createBrowserContext", {}), _client(), _no_owner)
    assert out["params"]["disposeOnDetach"] is True
    out = check(_msg("Target.createBrowserContext", {"disposeOnDetach": False}), _client(), _no_owner)
    assert out["params"]["disposeOnDetach"] is True
    for k, v in (("proxyServer", "direct://"), ("proxyBypassList", "*"), ("originsWithUniversalNetworkAccess", ["x"])):
        with pytest.raises(Refused):
            check(_msg("Target.createBrowserContext", {k: v}), _client(), _no_owner)


def test_targets_and_contexts_are_per_client():
    mine = _client(contexts={"c1"}, targets={"t1"})
    owner = {"t1": "c1", "t2": "c2", "t3": "c1"}.get
    check(_msg("Target.attachToTarget", {"targetId": "t1", "flatten": True}), mine, owner)
    check(_msg("Target.closeTarget", {"targetId": "t3"}), mine, owner)          # in my context
    check(_msg("Target.createTarget", {"url": "about:blank", "browserContextId": "c1"}), mine, owner)
    check(_msg("Target.disposeBrowserContext", {"browserContextId": "c1"}), mine, owner)
    for m in (_msg("Target.attachToTarget", {"targetId": "t2", "flatten": True}),
              _msg("Target.closeTarget", {"targetId": "t2"}), _msg("Target.activateTarget", {"targetId": "t2"}),
              _msg("Target.getTargetInfo", {"targetId": "t2"}),
              _msg("Target.createTarget", {"url": "about:blank", "browserContextId": "c2"}),
              _msg("Target.disposeBrowserContext", {"browserContextId": "c2"}),
              _msg("Target.attachToTarget", {"targetId": "t1", "flatten": False}),
              _msg("Browser.setDownloadBehavior", {"behavior": "deny", "browserContextId": "c2"})):
        with pytest.raises(Refused):
            check(m, mine, owner)


def test_bare_create_target_goes_to_the_implicit_context():
    c = _client(contexts={"ci"}, implicit="ci")
    out = check(_msg("Target.createTarget", {"url": "about:blank"}), c, _no_owner)
    assert out["params"]["browserContextId"] == "ci"
    with pytest.raises(Refused):
        check(_msg("Target.createTarget", {"url": "about:blank"}), _client(), _no_owner)


def test_malformed():
    for m in ({"method": "Page.enable"}, {"id": 1}, {"id": 1, "method": "nodot"},
              {"id": 1, "method": "Page.enable", "params": []}):
        with pytest.raises(Refused):
            check(m, _client(), _no_owner)


def test_events_of_other_clients_are_dropped():
    c = _client(contexts={"c1"})
    mine = {"method": "Target.targetCreated", "params": {"targetInfo": {"targetId": "t1", "browserContextId": "c1"}}}
    other = {"method": "Target.targetCreated", "params": {"targetInfo": {"targetId": "t9", "browserContextId": "c9"}}}
    assert filter_event(mine, c, _no_owner) and "t1" in c.targets
    assert not filter_event(other, c, _no_owner)
    assert not filter_event({"method": "Target.targetDestroyed", "params": {"targetId": "t9"}}, c, _no_owner)
    assert filter_event({"method": "Target.targetDestroyed", "params": {"targetId": "t1"}}, c, _no_owner)
    assert "t1" not in c.targets
    assert filter_event({"method": "Page.loadEventFired", "params": {}, "sessionId": "s"}, c, _no_owner)


# ── the token and the HTTP side ──────────────────────────────────────────────────────────

class _Resp:
    def __init__(self, status, body):
        self.status, self.body, self.headers = status, body, {"Content-Type": "text/plain"}


class _Conn:
    def respond(self, status, text):
        return _Resp(status, text)


class _Req:
    def __init__(self, path, headers=None):
        self.path, self.headers = path, headers or {}


def _front():
    return Front(Config(token=TOKEN, proxy_url="http://127.0.0.1:9", listen="127.0.0.1", port=0))


def test_token_header_or_query():
    f = _front()
    assert f.authorized(f"/?token={TOKEN}", {})
    assert f.authorized("/", {"Authorization": f"Bearer {TOKEN}"})
    assert not f.authorized("/?token=nope", {})
    assert not f.authorized("/", {})
    assert not f.authorized("/", {"Authorization": "Bearer "})


def test_http_routes():
    f = _front()
    f.port = 9222
    ws = {"Upgrade": "websocket"}
    assert f._http(_Conn(), _Req("/health")).status == 200
    assert f._http(_Conn(), _Req("/", ws)).status == 401
    assert f._http(_Conn(), _Req(f"/?token={TOKEN}", dict(ws, Origin="https://evil.example"))).status == 403
    assert f._http(_Conn(), _Req(f"/?token={TOKEN}", ws)) is None                       # handshake goes on
    assert f._http(_Conn(), _Req(f"/json/new?token={TOKEN}")).status == 404
    assert f._http(_Conn(), _Req(f"/json/list?token={TOKEN}")).status == 404
    r = f._http(_Conn(), _Req(f"/json/version?token={TOKEN}", {"Host": "crawler:9222"}))
    assert r.status == 200 and json.loads(r.body)["webSocketDebuggerUrl"].startswith("ws://crawler:9222/")
    f.clients = {i: Client(i) for i in range(f.cfg.max_clients)}
    assert f._http(_Conn(), _Req(f"/?token={TOKEN}", ws)).status == 503


# ── the egress relay over local sockets ──────────────────────────────────────────────────

def test_relay_adds_the_secret_and_drops_the_clients():
    async def go():
        seen = []

        async def upstream(r, w):
            seen.append(await r.read(4096))
            w.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await w.drain()
            w.close()
        up = await asyncio.start_server(upstream, "127.0.0.1", 0)
        relay = await cc.AuthRelay(f"http://127.0.0.1:{up.sockets[0].getsockname()[1]}", "sekret").start()
        try:
            r, w = await asyncio.open_connection("127.0.0.1", relay.port)
            w.write(b"CONNECT example.org:443 HTTP/1.1\r\nHost: example.org:443\r\n"
                    b"Proxy-Authorization: Basic Zm9vOmJhcg==\r\n\r\n")
            await w.drain()
            out = await asyncio.wait_for(r.read(4096), 5)
            w.close()
        finally:
            await relay.close()
            up.close()
        return out, seen[0]
    out, head = asyncio.run(go())
    assert out.startswith(b"HTTP/1.1 200")
    want = b"Proxy-Authorization: Basic " + base64.b64encode(b"eri:sekret")
    assert head.startswith(b"CONNECT example.org:443 HTTP/1.1\r\n") and want in head
    assert b"Zm9vOmJhcg==" not in head


def test_relay_fails_closed_when_egress_is_down():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    dead = s.getsockname()[1]
    s.close()

    async def go():
        relay = await cc.AuthRelay(f"http://127.0.0.1:{dead}", "x", connect_timeout=2).start()
        try:
            r, w = await asyncio.open_connection("127.0.0.1", relay.port)
            w.write(b"GET http://example.org/ HTTP/1.1\r\nHost: example.org\r\n\r\n")
            await w.drain()
            out = await asyncio.wait_for(r.read(4096), 5)
            w.close()
            return out
        finally:
            await relay.close()
    assert asyncio.run(go()).startswith(b"HTTP/1.1 502")


# ── lifecycle without a real browser ─────────────────────────────────────────────────────

class _FakeChrome:
    def __init__(self, rss=10.0):
        self.running, self.rss, self.stopped, self.udd, self.ws_url = True, rss, 0, "/tmp/x", "ws://x"

    def rss_mb(self):
        return self.rss

    async def stop(self):
        self.stopped += 1
        self.running = False


def test_idle_stop_and_memory_cap():
    async def go():
        f = _front()
        f.chrome = _FakeChrome()
        f.last_activity = time.monotonic()
        await f._reap_once()
        assert f.chrome is not None and f.chrome.stopped == 0          # not idle yet
        f.last_activity = time.monotonic() - f.cfg.idle_s - 1
        ch = f.chrome
        await f._reap_once()
        assert ch.stopped == 1 and f.chrome is None
        f.chrome = _FakeChrome(rss=f.cfg.max_rss_mb + 1)
        f.last_activity = time.monotonic()
        ch = f.chrome
        await f._reap_once()
        assert ch.stopped == 1
    asyncio.run(go())


def test_chromium_args_keep_egress_flags_and_no_open_port():
    args = cc.CHROMIUM_ARGS
    assert "--remote-debugging-address=127.0.0.1" in args
    assert not any(a.startswith("--remote-allow-origins") for a in args)
    assert "--disable-extensions" in args and "--disable-quic" in args
    assert sum(a.startswith("--disable-features") for a in args) == 1    # a second one would override the first
