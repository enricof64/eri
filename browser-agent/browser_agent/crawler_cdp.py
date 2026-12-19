# SPDX-License-Identifier: MPL-2.0
"""External-crawler CDP endpoint of ERI's browser image (SPEC §953). OFF by default.

    BROWSER_CRAWLER_CDP=1 python -m browser_agent.crawler_cdp

A web crawler that renders pages through the Chrome DevTools Protocol (CDP) needs a Chromium
it can talk to over a WebSocket. This module gives it one, from the same image as
`browser-agent`, without giving it anything of `browser-agent`:

- **Its own container, its own process.** It never runs inside `browser-agent`: no `/data`
  volume, no saved logins, no credential hand-off, no session or owner of the agent. It refuses
  to start when any of those is configured in its environment (`refusals`).
- **An ephemeral Chromium.** Started on the first CDP message of a client (lazy), with a fresh
  `--user-data-dir` in `/tmp` (tmpfs in compose), stopped and deleted after
  `BROWSER_CRAWLER_IDLE_S` seconds without clients: no RAM at rest, nothing kept between runs.
- **Every byte through `browser-egress`.** Chromium's only proxy is a relay on 127.0.0.1 that
  adds the egress secret (`Proxy-Authorization`) and chains to `BROWSER_PROXY`; no bypass, not
  even loopback. If the egress proxy does not answer, the relay answers 502 and the page fails:
  there is no direct path (and in compose the container has no route out at all).
- **A filtering front, not raw CDP.** Chromium's own debugging port listens on 127.0.0.1 only.
  Clients reach the front (`BROWSER_CRAWLER_CDP_PORT`, 9222), which wants the token
  (`?token=` or `Authorization: Bearer`), refuses browser-originated requests (an `Origin`
  header), opens one upstream connection per client and checks every message against an
  allowlist (`check`): only page-level domains, no `Browser.*` management, no downloads, no file
  uploads, no `file:` or `chrome:` URLs, no per-context proxy override, no target or context
  that the client did not create.
- **Caps.** Clients, contexts, pages, page lifetime, connection lifetime, Chromium's memory
  (the whole process group is restarted over the cap), message size.
- **Logs** say what was refused and the counts, never a URL, never a parameter.
"""
from __future__ import annotations

import asyncio
import base64
import glob
import hmac
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, urlsplit

from . import netpolicy
from .proxy import MAX_HEADERS, MAX_LINE

log = logging.getLogger("browser-agent.crawler")

FLAG = "BROWSER_CRAWLER_CDP"
MIN_TOKEN = 24
CDP_ERROR = -32000

# Domains a crawler needs to load, wait for and read a page. Anything else (Storage, IO,
# SystemInfo, Tethering, Tracing, ServiceWorker, Extensions, PWA, Memory, ...) is refused.
ALLOWED_DOMAINS = frozenset({
    "Page", "Runtime", "Network", "Fetch", "Emulation", "DOM", "DOMSnapshot", "CSS", "Accessibility",
    "Input", "Log", "Performance", "Inspector", "Security", "Console", "Target", "Browser"})
# Inside the allowed domains: what reads local files, writes to disk, weakens TLS for the whole
# browser, reaches outside the page's own network stack, or controls other targets.
DENIED_METHODS = frozenset({
    "DOM.setFileInputFiles", "DOM.getFileInfo", "Input.dispatchDragEvent", "Input.setInterceptDrags",
    "Network.loadNetworkResource", "Network.getAllCookies",
    "Security.setIgnoreCertificateErrors", "Security.setOverrideCertificateErrors",
    "Security.handleCertificateError", "Page.crash",
    "Target.attachToBrowserTarget", "Target.exposeDevToolsProtocol", "Target.setRemoteLocations",
    "Target.getTargets", "Target.sendMessageToTarget", "Target.openDevTools"})
# Methods allowed without a sessionId (on the browser target itself).
BROWSER_SCOPE = frozenset({
    "Browser.getVersion", "Browser.setDownloadBehavior", "Target.createBrowserContext",
    "Target.disposeBrowserContext", "Target.getBrowserContexts", "Target.createTarget", "Target.closeTarget",
    "Target.attachToTarget", "Target.activateTarget", "Target.detachFromTarget", "Target.getTargetInfo",
    "Target.setDiscoverTargets", "Target.autoAttachRelated"})
BROWSER_METHODS_ANY_SCOPE = frozenset({"Browser.getVersion", "Browser.setDownloadBehavior"})
CONTEXT_PROXY_KEYS = ("proxyServer", "proxyBypassList", "originsWithUniversalNetworkAccess")
TARGET_EVENTS = frozenset({"Target.targetCreated", "Target.targetInfoChanged", "Target.targetDestroyed",
                           "Target.targetCrashed"})

CHROMIUM_ARGS = (
    "--no-sandbox",                       # as the agent's Chromium (Playwright's default); cap_drop ALL in compose
    "--disable-extensions", "--disable-component-extensions-with-background-pages", "--disable-file-system",
    "--disable-component-update", "--disable-default-apps", "--disable-sync", "--disable-domain-reliability",
    "--disable-client-side-phishing-detection", "--no-first-run", "--no-default-browser-check",
    "--disable-gpu", "--mute-audio", "--deny-permission-prompts", "--disable-notifications",
    "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
) + netpolicy.CHROMIUM_EGRESS_ARGS


class Refused(Exception):
    """A CDP message the policy does not forward (the message is safe to log and to return)."""


def enabled(env: Optional[Dict[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return str(env.get(FLAG, "")).strip().lower() in ("1", "true", "yes", "on")


def _secret(name: str, env: Optional[Dict[str, str]] = None) -> str:
    env = os.environ if env is None else env
    path = env.get(name + "_FILE", "")
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return str(env.get(name, "")).strip()


def _num(env: Dict[str, str], name: str, default: float, lo: float) -> float:
    try:
        return max(lo, float(env.get(name, default)))
    except (TypeError, ValueError):
        return default


@dataclass
class Config:
    token: str
    proxy_url: str                  # the egress proxy (browser-egress), http://host:port
    proxy_secret: str = ""
    listen: str = "0.0.0.0"
    port: int = 9222
    idle_s: float = 60
    max_clients: int = 4
    max_contexts: int = 8
    max_pages: int = 8
    page_timeout_s: float = 120
    max_conn_s: float = 900
    max_rss_mb: int = 1024
    max_message_mb: int = 64
    chrome: str = ""

    @classmethod
    def from_env(cls, env: Optional[Dict[str, str]] = None) -> "Config":
        env = os.environ if env is None else env
        return cls(
            token=_secret("BROWSER_CRAWLER_CDP_TOKEN", env),
            proxy_url=str(env.get("BROWSER_PROXY", "")).strip(),
            proxy_secret=_secret("BROWSER_PROXY_SECRET", env),
            listen=str(env.get("BROWSER_CRAWLER_CDP_LISTEN", "0.0.0.0")).strip() or "0.0.0.0",
            port=int(_num(env, "BROWSER_CRAWLER_CDP_PORT", 9222, 1)),
            idle_s=_num(env, "BROWSER_CRAWLER_IDLE_S", 60, 5),
            max_clients=int(_num(env, "BROWSER_CRAWLER_MAX_CLIENTS", 4, 1)),
            max_contexts=int(_num(env, "BROWSER_CRAWLER_MAX_CONTEXTS", 8, 1)),
            max_pages=int(_num(env, "BROWSER_CRAWLER_MAX_PAGES", 8, 1)),
            page_timeout_s=_num(env, "BROWSER_CRAWLER_PAGE_TIMEOUT_S", 120, 5),
            max_conn_s=_num(env, "BROWSER_CRAWLER_MAX_CONN_S", 900, 10),
            max_rss_mb=int(_num(env, "BROWSER_CRAWLER_MAX_RSS_MB", 1024, 128)),
            max_message_mb=int(_num(env, "BROWSER_CRAWLER_MAX_MESSAGE_MB", 64, 1)),
            chrome=str(env.get("BROWSER_CRAWLER_CHROME", "")).strip())


def refusals(env: Optional[Dict[str, str]] = None, data_dir: str = "/data") -> List[str]:
    """Why this process must not start (empty = it may). The crawler shares no state with
    `browser-agent`: anything of the agent in its environment means a wrong deployment."""
    env = os.environ if env is None else env
    out = []
    tok = _secret("BROWSER_CRAWLER_CDP_TOKEN", env)
    if len(tok) < MIN_TOKEN:
        out.append(f"BROWSER_CRAWLER_CDP_TOKEN (or _FILE) must be set, at least {MIN_TOKEN} characters "
                   "(openssl rand -hex 32): CDP has no authentication of its own")
    proxy = str(env.get("BROWSER_PROXY", "")).strip()
    if not proxy:
        out.append("BROWSER_PROXY must name the egress proxy (http://browser-egress:3128): "
                   "the crawler never goes out directly")
    elif urlsplit(proxy).scheme != "http" or not urlsplit(proxy).hostname:
        out.append("BROWSER_PROXY must be http://host:port")
    for name in ("BROWSER_PROFILE_KEY", "BROWSER_PROFILE_KEY_FILE", "BROWSER_AGENT_TOKEN", "BROWSER_AGENT_TOKEN_FILE"):
        if str(env.get(name, "")).strip():
            out.append(f"{name} is set: that is browser-agent's, the crawler must not have it")
    if str(env.get("CREDENTIAL_HANDOFF", "")).strip().lower() in ("1", "true", "yes", "on"):
        out.append("CREDENTIAL_HANDOFF is on: the crawler never handles credentials")
    if os.path.ismount(data_dir):
        out.append(f"{data_dir} is a mounted volume: the crawler must not see browser-agent's saved logins")
    prof = str(env.get("BROWSER_PROFILES_DIR", os.path.join(data_dir, "profiles")))
    if os.path.isdir(prof) and os.listdir(prof):
        out.append("the saved-logins directory is not empty: the crawler must not see it")
    return out


# ── the policy: pure functions over one client's state ─────────────────────────────────────

@dataclass
class Client:
    """One external CDP connection: what it created, what it may touch."""
    id: int
    contexts: Set[str] = field(default_factory=set)
    targets: Set[str] = field(default_factory=set)
    implicit_ctx: str = ""
    pending: Dict[Tuple[Optional[str], Any], Tuple[str, Dict[str, Any]]] = field(default_factory=dict)
    opened: float = field(default_factory=time.monotonic)
    up: Any = None
    ws: Any = None


def url_allowed(url: Any) -> bool:
    """http(s), about:blank and data: only: never file:, chrome:, devtools:, view-source:, javascript: ..."""
    u = str(url or "").strip()
    if not u:
        return True
    low = u.lower()
    if low == "about:blank" or low.startswith("about:blank#") or low.startswith("about:blank?"):
        return True
    if low.startswith("data:"):
        return True
    try:
        parts = urlsplit(u)
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)


def check(msg: Dict[str, Any], client: Client, owner_of: Callable[[str], Optional[str]]) -> Dict[str, Any]:
    """The message to forward (possibly rewritten), or `Refused`. `owner_of(target_id)` = the
    browser context of a target known to the front (None if unknown)."""
    method = msg.get("method")
    if not isinstance(method, str) or "." not in method or not isinstance(msg.get("id"), int):
        raise Refused("malformed message")
    params = msg.get("params") or {}
    if not isinstance(params, dict):
        raise Refused("malformed params")
    domain = method.split(".", 1)[0]
    session = msg.get("sessionId")
    if domain not in ALLOWED_DOMAINS:
        raise Refused(f"domain {domain} is not available")
    if method in DENIED_METHODS:
        raise Refused(f"{method} is not available")
    if domain == "Browser" and method not in BROWSER_METHODS_ANY_SCOPE:
        raise Refused(f"{method} is not available")
    if session is None and method not in BROWSER_SCOPE:
        raise Refused(f"{method} needs a page session")
    if method in ("Browser.setDownloadBehavior", "Page.setDownloadBehavior"):
        if params.get("behavior") != "deny":
            raise Refused("downloads are disabled")
        ctx = params.get("browserContextId")
        if ctx is not None and ctx not in client.contexts:
            raise Refused("not your browser context")

    def own_target(tid: Any) -> None:
        if not isinstance(tid, str) or not tid:
            raise Refused("missing targetId")
        if tid in client.targets or owner_of(tid) in client.contexts:
            return
        raise Refused("not your target")

    def own_ctx(ctx: Any) -> None:
        if ctx not in client.contexts:
            raise Refused("not your browser context")

    if method == "Target.createBrowserContext":
        bad = [k for k in CONTEXT_PROXY_KEYS if params.get(k)]
        if bad:
            raise Refused("a per-context proxy is not allowed: all traffic goes through the egress proxy")
        params = {k: v for k, v in params.items() if k not in CONTEXT_PROXY_KEYS}
        params["disposeOnDetach"] = True          # the context dies with the client's connection
    elif method == "Target.disposeBrowserContext":
        own_ctx(params.get("browserContextId"))
    elif method == "Target.createTarget":
        if not url_allowed(params.get("url")):
            raise Refused("only http(s), about:blank and data: URLs")
        ctx = params.get("browserContextId")
        if ctx is None:
            if not client.implicit_ctx:
                raise Refused("no browser context")      # the front creates one before calling check
            params = dict(params, browserContextId=client.implicit_ctx)
        else:
            own_ctx(ctx)
    elif method in ("Target.closeTarget", "Target.activateTarget", "Target.autoAttachRelated"):
        own_target(params.get("targetId"))
    elif method == "Target.attachToTarget":
        own_target(params.get("targetId"))
        if params.get("flatten") is not True:
            raise Refused("only flat sessions (flatten: true)")
    elif method == "Target.getTargetInfo":
        if params.get("targetId") is not None:
            own_target(params.get("targetId"))
    elif method == "Target.detachFromTarget":
        if params.get("targetId") is not None:
            own_target(params.get("targetId"))
    elif method == "Target.setAutoAttach":
        if params.get("flatten") is not True:
            raise Refused("only flat sessions (flatten: true)")
    elif method == "Page.navigate":
        if not url_allowed(params.get("url")):
            raise Refused("only http(s), about:blank and data: URLs")
    elif method in ("Fetch.continueRequest", "Network.continueInterceptedRequest"):
        if params.get("url") is not None and not url_allowed(params.get("url")):
            raise Refused("only http(s) URLs")
    out = dict(msg)
    out["params"] = params
    return out


def filter_event(msg: Dict[str, Any], client: Client, owner_of: Callable[[str], Optional[str]]) -> bool:
    """Whether an upstream event reaches the client (target discovery of other clients: no)."""
    method = msg.get("method")
    params = msg.get("params") or {}
    if method in TARGET_EVENTS:
        info = params.get("targetInfo") or {}
        tid = info.get("targetId") or params.get("targetId")
        ctx = info.get("browserContextId") or owner_of(str(tid or ""))
        if tid in client.targets or ctx in client.contexts:
            if method == "Target.targetDestroyed":
                client.targets.discard(tid)
            elif tid:
                client.targets.add(tid)
            return True
        return False
    if method == "Target.attachedToTarget":
        info = params.get("targetInfo") or {}
        if info.get("targetId"):
            client.targets.add(info["targetId"])
    return True


# ── the egress relay: Chromium -> 127.0.0.1 -> browser-egress, with the secret ─────────────

class AuthRelay:
    """A forward-proxy hop on 127.0.0.1 that adds `Proxy-Authorization` and chains to the egress
    proxy. Chromium cannot carry proxy credentials on its command line, and the external CDP
    client will not answer a 407 for us. No policy here: browser-egress decides."""

    def __init__(self, upstream: str, secret: str = "", *, connect_timeout: float = 10.0,
                 idle_timeout: float = 120.0, max_conns: int = 128):
        u = urlsplit(upstream)
        if u.scheme != "http" or not u.hostname:
            raise ValueError("upstream proxy must be http://host:port")
        self.up_host, self.up_port = u.hostname, u.port or 3128
        self._auth = ("Proxy-Authorization: Basic " + base64.b64encode(b"eri:" + secret.encode()).decode()
                      if secret else "")
        self.connect_timeout, self.idle_timeout = connect_timeout, idle_timeout
        self._sem = asyncio.Semaphore(max_conns)
        self._server: Optional[asyncio.base_events.Server] = None
        self.port = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def start(self) -> "AuthRelay":
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0, limit=MAX_LINE * 4)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async with self._sem:
            try:
                await self._serve(reader, writer)
            except Exception as e:  # noqa: BLE001 - one bad connection never stops the relay
                log.debug("relay connection error: %s", type(e).__name__)
            finally:
                try:
                    writer.close()
                except Exception:  # noqa: BLE001
                    pass

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        line = await asyncio.wait_for(reader.readline(), self.idle_timeout)
        if not line or len(line) > MAX_LINE:
            return
        head = [line.decode("latin-1").rstrip("\r\n")]
        n = 0
        while True:
            h = await asyncio.wait_for(reader.readline(), self.idle_timeout)
            if h in (b"\r\n", b"\n", b""):
                break
            n += 1
            if len(h) > MAX_LINE or n > MAX_HEADERS:
                return
            text = h.decode("latin-1").rstrip("\r\n")
            if text.split(":", 1)[0].strip().lower() == "proxy-authorization":
                continue                                 # only ours goes upstream
            head.append(text)
        if self._auth:
            head.append(self._auth)
        try:
            up_r, up_w = await asyncio.wait_for(asyncio.open_connection(self.up_host, self.up_port),
                                                self.connect_timeout)
        except (OSError, asyncio.TimeoutError):
            # fail closed: no egress, no page (Chromium never falls back to a direct connection)
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return
        up_w.write(("\r\n".join(head) + "\r\n\r\n").encode("latin-1"))
        await up_w.drain()

        async def pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
            try:
                while True:
                    chunk = await asyncio.wait_for(src.read(65536), self.idle_timeout)
                    if not chunk:
                        break
                    dst.write(chunk)
                    await dst.drain()
            except Exception:  # noqa: BLE001
                pass
            finally:
                try:
                    dst.close()
                except Exception:  # noqa: BLE001
                    pass

        await asyncio.gather(pump(reader, up_w), pump(up_r, writer))


# ── Chromium, one ephemeral process group ─────────────────────────────────────────────────

def find_chrome(explicit: str = "") -> str:
    if explicit:
        return explicit
    root = os.getenv("PLAYWRIGHT_BROWSERS_PATH", "/ms-playwright")
    for pattern in ("chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell",
                    "chromium-*/chrome-linux64/chrome", "chromium-*/chrome-linux/chrome"):
        hits = sorted(glob.glob(os.path.join(root, pattern)))
        if hits:
            return hits[-1]
    found = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
    if not found:
        raise RuntimeError("no Chromium found (BROWSER_CRAWLER_CHROME)")
    return found


def _reap_orphans() -> None:
    """As PID 1 of its container (no `init: true`), this process inherits Chromium's grandchildren
    when the group is killed: reap them, or they stay as zombies (and count against pids_limit).
    Called after Chromium's own process was awaited, so no other child of ours is pending."""
    if os.getpid() != 1:
        return
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


class Chromium:
    """`--user-data-dir` in a fresh temporary directory, debugging port on 127.0.0.1 only,
    a minimal environment (no secret of this process reaches it), output discarded."""

    def __init__(self, exe: str, proxy_url: str):
        self.exe, self.proxy_url = exe, proxy_url
        self.proc: Optional[asyncio.subprocess.Process] = None
        self.udd = ""
        self.ws_url = ""

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def start(self, timeout: float = 20.0) -> str:
        self.udd = tempfile.mkdtemp(prefix="crawler-chromium-")
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": self.udd, "TMPDIR": self.udd,
               "LANG": os.getenv("LANG", "C.UTF-8"), "TZ": os.getenv("TZ", "UTC")}
        args = [self.exe, f"--user-data-dir={self.udd}", f"--proxy-server={self.proxy_url}",
                "--proxy-bypass-list=<-loopback>", *CHROMIUM_ARGS, "about:blank"]
        self.proc = await asyncio.create_subprocess_exec(
            *args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=env, start_new_session=True)
        port_file = os.path.join(self.udd, "DevToolsActivePort")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.returncode is not None:
                break
            try:
                with open(port_file, encoding="utf-8") as f:
                    lines = f.read().split("\n")
                if len(lines) >= 2 and lines[0].strip().isdigit() and lines[1].startswith("/devtools/browser/"):
                    self.ws_url = f"ws://127.0.0.1:{int(lines[0])}{lines[1].strip()}"
                    return self.ws_url
            except OSError:
                pass
            await asyncio.sleep(0.05)
        await self.stop()
        raise RuntimeError("Chromium did not start")

    def rss_mb(self) -> float:
        if not self.running:
            return 0.0
        pgid = self.proc.pid
        page = os.sysconf("SC_PAGE_SIZE")
        total = 0
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                with open(f"/proc/{d}/stat", encoding="ascii", errors="replace") as f:
                    rest = f.read().rsplit(")", 1)[1].split()
                if int(rest[2]) == pgid:              # field 5: process group
                    total += int(rest[21]) * page     # field 24: rss pages
            except (OSError, IndexError, ValueError):
                continue
        return total / (1024 * 1024)

    async def stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None and proc.returncode is None:
            for sig, wait in ((signal.SIGTERM, 3.0), (signal.SIGKILL, 3.0)):
                try:
                    os.killpg(proc.pid, sig)
                except ProcessLookupError:
                    break
                try:
                    await asyncio.wait_for(proc.wait(), wait)
                    break
                except asyncio.TimeoutError:
                    continue
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)       # stragglers of the group (zygote, renderers)
            except (ProcessLookupError, PermissionError):
                pass
        _reap_orphans()
        if self.udd:
            for _ in range(20):                 # a dying child may still write: retry until it is gone
                shutil.rmtree(self.udd, ignore_errors=True)
                if not os.path.exists(self.udd):
                    break
                await asyncio.sleep(0.1)
            if os.path.exists(self.udd):
                log.warning("could not delete the crawler's profile directory")
            self.udd = ""
        self.ws_url = ""


# ── a minimal CDP client for the front's own connection ──────────────────────────────────

class Admin:
    def __init__(self, ws: Any, on_event: Callable[[Dict[str, Any]], None]):
        self.ws, self.on_event = ws, on_event
        self._seq = 0
        self._wait: Dict[int, asyncio.Future] = {}
        self._task = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                if "id" in msg:
                    fut = self._wait.pop(msg["id"], None)
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                else:
                    try:
                        self.on_event(msg)
                    except Exception as e:  # noqa: BLE001
                        log.debug("admin event error: %s", type(e).__name__)
        except Exception:  # noqa: BLE001
            pass
        finally:
            for fut in self._wait.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("chromium connection closed"))

    async def call(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 10.0) -> Dict[str, Any]:
        self._seq += 1
        fut = asyncio.get_running_loop().create_future()
        self._wait[self._seq] = fut
        await self.ws.send(json.dumps({"id": self._seq, "method": method, "params": params or {}}))
        msg = await asyncio.wait_for(fut, timeout)
        if "error" in msg:
            raise RuntimeError(str((msg.get("error") or {}).get("message", "error"))[:120])
        return msg.get("result") or {}

    async def close(self) -> None:
        self._task.cancel()
        try:
            await self.ws.close()
        except Exception:  # noqa: BLE001
            pass


# ── the front ────────────────────────────────────────────────────────────────────────────

class Front:
    def __init__(self, cfg: Config, *, relay_upstream: Optional[str] = None):
        self.cfg = cfg
        self.relay = AuthRelay(relay_upstream or cfg.proxy_url, cfg.proxy_secret)
        self.chrome: Optional[Chromium] = None
        self.admin: Optional[Admin] = None
        self.clients: Dict[int, Client] = {}
        self.ctx_owner: Dict[str, int] = {}             # browser context -> client id
        self.targets: Dict[str, Dict[str, Any]] = {}    # target id -> {ctx, type, born}
        self.last_activity = time.monotonic()
        self.launches = 0
        self._seq = 0
        self._lock = asyncio.Lock()
        self._server = None
        self._tasks: List[asyncio.Task] = []

    # lifecycle ------------------------------------------------------------------------------
    async def start(self) -> "Front":
        from websockets.asyncio.server import serve
        await self.relay.start()
        logging.getLogger("websockets").setLevel(logging.WARNING)    # the request path carries the token
        self._server = await serve(self._handler, self.cfg.listen, self.cfg.port, process_request=self._http,
                                   max_size=self.cfg.max_message_mb * 1024 * 1024, server_header=None,
                                   compression=None, ping_interval=30, ping_timeout=30)
        self.port = self._server.sockets[0].getsockname()[1] if self.cfg.port == 0 else self.cfg.port
        self._tasks.append(asyncio.create_task(self._reaper()))
        log.info("external-crawler CDP endpoint on %s:%d (Chromium starts on first use)", self.cfg.listen, self.port)
        return self

    async def close(self) -> None:
        for t in self._tasks:
            t.cancel()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        await self._stop_chrome("shutdown")
        await self.relay.close()

    @property
    def chrome_running(self) -> bool:
        return self.chrome is not None and self.chrome.running

    async def ensure_chrome(self) -> str:
        async with self._lock:
            if self.chrome_running and self.admin is not None:
                return self.chrome.ws_url
            from websockets.asyncio.client import connect
            self.chrome = Chromium(find_chrome(self.cfg.chrome), self.relay.url)
            url = await self.chrome.start()
            self.launches += 1
            ws = await connect(url, max_size=self.cfg.max_message_mb * 1024 * 1024, open_timeout=10,
                               ping_interval=None, compression=None)
            self.admin = Admin(ws, self._on_admin_event)
            await self.admin.call("Target.setDiscoverTargets", {"discover": True})
            await self.admin.call("Browser.setDownloadBehavior", {"behavior": "deny"})
            log.info("chromium started (launch %d)", self.launches)
            return url

    async def _stop_chrome(self, why: str) -> None:
        async with self._lock:
            for c in list(self.clients.values()):
                try:
                    await c.ws.close(1013, "browser restarted")
                except Exception:  # noqa: BLE001
                    pass
            if self.admin is not None:
                await self.admin.close()
                self.admin = None
            if self.chrome is not None:
                was = self.chrome.running
                await self.chrome.stop()
                self.chrome = None
                if was:
                    log.info("chromium stopped (%s)", why)
            self.ctx_owner.clear()
            self.targets.clear()

    def owner_of(self, tid: str) -> Optional[str]:
        t = self.targets.get(tid)
        return t["ctx"] if t else None

    def _pages_in_client_contexts(self) -> List[str]:
        return [tid for tid, t in self.targets.items() if t["type"] == "page" and t["ctx"] in self.ctx_owner]

    def _on_admin_event(self, msg: Dict[str, Any]) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method in ("Target.targetCreated", "Target.targetInfoChanged"):
            info = params.get("targetInfo") or {}
            tid = info.get("targetId")
            if not tid:
                return
            known = self.targets.get(tid)
            self.targets[tid] = {"ctx": info.get("browserContextId"), "type": info.get("type"),
                                 "born": known["born"] if known else time.monotonic()}
            if method == "Target.targetCreated" and info.get("type") == "page" and \
                    info.get("browserContextId") in self.ctx_owner and \
                    len(self._pages_in_client_contexts()) > self.cfg.max_pages:
                log.info("page cap reached (%d): closing a new page", self.cfg.max_pages)
                asyncio.create_task(self._close_target(tid))
        elif method == "Target.targetDestroyed":
            self.targets.pop(params.get("targetId"), None)

    async def _close_target(self, tid: str) -> None:
        if self.admin is not None:
            try:
                await self.admin.call("Target.closeTarget", {"targetId": tid})
            except Exception:  # noqa: BLE001
                pass

    async def _reaper(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                await self._reap_once()
            except Exception as e:  # noqa: BLE001
                log.debug("reaper error: %s", type(e).__name__)

    async def _reap_once(self) -> None:
        now = time.monotonic()
        if self.chrome is not None and not self.chrome.running:
            await self._stop_chrome("chromium exited")
            return
        for c in list(self.clients.values()):
            if now - c.opened > self.cfg.max_conn_s:
                log.info("client %d closed: connection older than %ds", c.id, int(self.cfg.max_conn_s))
                try:
                    await c.ws.close(1008, "connection lifetime exceeded")
                except Exception:  # noqa: BLE001
                    pass
        for tid in self._pages_in_client_contexts():
            if now - self.targets[tid]["born"] > self.cfg.page_timeout_s:
                log.info("page closed: older than %ds", int(self.cfg.page_timeout_s))
                self.targets[tid]["born"] = now            # do not ask twice per tick
                await self._close_target(tid)
        if self.chrome_running:
            rss = self.chrome.rss_mb()
            if rss > self.cfg.max_rss_mb:
                log.warning("chromium over its memory cap (%d MiB > %d MiB): restarted", int(rss), self.cfg.max_rss_mb)
                await self._stop_chrome("memory cap")
                return
            if not self.clients and now - self.last_activity > self.cfg.idle_s:
                await self._stop_chrome(f"idle {int(self.cfg.idle_s)}s")

    # HTTP side: auth, discovery, health -----------------------------------------------------
    def authorized(self, path: str, headers: Any) -> bool:
        got = ""
        auth = headers.get("Authorization") or ""
        if auth.startswith("Bearer "):
            got = auth[7:].strip()
        else:
            q = parse_qs(urlsplit(path).query)
            got = (q.get("token") or [""])[0]
        return bool(got) and hmac.compare_digest(got.encode(), self.cfg.token.encode())

    def _http(self, connection: Any, request: Any):
        path = request.path or "/"
        route = urlsplit(path).path.rstrip("/") or "/"
        if route == "/health":
            return self._json(connection, 200, {"ok": True, "chromium": self.chrome_running,
                                                "clients": len(self.clients)})
        if not self.authorized(path, request.headers):
            log.info("refused connection: bad or missing token")
            return connection.respond(401, "unauthorized\n")
        if request.headers.get("Origin"):
            log.info("refused connection: a browser origin")
            return connection.respond(403, "browser origins are not allowed\n")
        if route == "/json/version":
            host = request.headers.get("Host") or f"127.0.0.1:{self.port}"
            q = urlsplit(path).query
            return self._json(connection, 200, {
                "Browser": "HeadlessChrome", "Protocol-Version": "1.3",
                "webSocketDebuggerUrl": f"ws://{host}/devtools/browser/crawler" + (f"?{q}" if q else "")})
        if route.startswith("/json"):
            return connection.respond(404, "not available\n")       # /json/new, /json/list, ...: no
        if (request.headers.get("Upgrade") or "").lower() != "websocket":
            return connection.respond(404, "not found\n")
        if len(self.clients) >= self.cfg.max_clients:
            log.info("refused connection: %d clients already", len(self.clients))
            return connection.respond(503, "too many clients\n")
        return None

    @staticmethod
    def _json(connection: Any, status: int, body: Dict[str, Any]):
        resp = connection.respond(status, json.dumps(body))
        del resp.headers["Content-Type"]
        resp.headers["Content-Type"] = "application/json"
        return resp

    # WebSocket side -------------------------------------------------------------------------
    async def _handler(self, ws: Any) -> None:
        from websockets.asyncio.client import connect
        self._seq += 1
        c = Client(self._seq, ws=ws)
        self.clients[c.id] = c
        self.last_activity = time.monotonic()
        log.info("client %d connected (%d open)", c.id, len(self.clients))
        down: Optional[asyncio.Task] = None
        try:
            first = await ws.recv()
            url = await self.ensure_chrome()
            c.up = await connect(url, max_size=self.cfg.max_message_mb * 1024 * 1024, open_timeout=10,
                                 ping_interval=None, compression=None)
            down = asyncio.create_task(self._downstream(c))
            await self._from_client(c, first)
            async for raw in ws:
                await self._from_client(c, raw)
        except Exception as e:  # noqa: BLE001 - one client never stops the front
            log.info("client %d ended: %s", c.id, type(e).__name__)
        finally:
            if down is not None:
                down.cancel()
            if c.up is not None:
                try:
                    await c.up.close()
                except Exception:  # noqa: BLE001
                    pass
            for ctx in list(c.contexts):
                self.ctx_owner.pop(ctx, None)
                if self.admin is not None:
                    try:
                        await self.admin.call("Target.disposeBrowserContext", {"browserContextId": ctx}, timeout=5)
                    except Exception:  # noqa: BLE001 - disposeOnDetach already did it
                        pass
            self.clients.pop(c.id, None)
            self.last_activity = time.monotonic()
            log.info("client %d disconnected (%d open)", c.id, len(self.clients))

    async def _error(self, c: Client, msg: Any, why: str) -> None:
        out: Dict[str, Any] = {"id": msg.get("id") if isinstance(msg, dict) else None,
                               "error": {"code": CDP_ERROR, "message": f"blocked by crawler policy: {why}"}}
        if isinstance(msg, dict) and msg.get("sessionId"):
            out["sessionId"] = msg["sessionId"]
        await c.ws.send(json.dumps(out))

    async def _new_context(self, c: Client) -> str:
        if len(self.ctx_owner) >= self.cfg.max_contexts:
            raise Refused(f"browser context cap reached ({self.cfg.max_contexts})")
        res = await self.admin.call("Target.createBrowserContext", {"disposeOnDetach": False})
        ctx = res["browserContextId"]
        await self._adopt_context(c, ctx)
        return ctx

    async def _adopt_context(self, c: Client, ctx: str) -> None:
        c.contexts.add(ctx)
        self.ctx_owner[ctx] = c.id
        try:
            await self.admin.call("Browser.setDownloadBehavior", {"behavior": "deny", "browserContextId": ctx})
        except Exception:  # noqa: BLE001 - downloads stay at Chromium's default for headless: none saved
            log.warning("could not deny downloads in a new context")

    async def _from_client(self, c: Client, raw: Any) -> None:
        self.last_activity = time.monotonic()
        try:
            msg = json.loads(raw)
        except (TypeError, ValueError):
            await self._error(c, {}, "not JSON")
            return
        if not isinstance(msg, dict):
            await self._error(c, {}, "not a CDP message")
            return
        try:
            method = msg.get("method")
            if method == "Target.createBrowserContext" and len(self.ctx_owner) >= self.cfg.max_contexts:
                raise Refused(f"browser context cap reached ({self.cfg.max_contexts})")
            if method == "Target.createTarget":
                if len(self._pages_in_client_contexts()) >= self.cfg.max_pages:
                    raise Refused(f"page cap reached ({self.cfg.max_pages})")
                if (msg.get("params") or {}).get("browserContextId") is None and not c.implicit_ctx:
                    c.implicit_ctx = await self._new_context(c)
            out = check(msg, c, self.owner_of)
        except Refused as e:
            log.info("client %d refused %s: %s", c.id, str(msg.get("method"))[:64], e)
            await self._error(c, msg, str(e))
            return
        c.pending[(out.get("sessionId"), out["id"])] = (out["method"], out["params"])
        await c.up.send(json.dumps(out))

    async def _downstream(self, c: Client) -> None:
        try:
            async for raw in c.up:
                msg = json.loads(raw)
                if "id" in msg:
                    req = c.pending.pop((msg.get("sessionId"), msg["id"]), None)
                    if req is not None and "result" in msg:
                        msg = await self._after(c, req, msg)
                    await c.ws.send(json.dumps(msg))
                elif filter_event(msg, c, self.owner_of):
                    await c.ws.send(raw if isinstance(raw, str) else raw.decode())
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                await c.ws.close(1011, "browser connection closed")
            except Exception:  # noqa: BLE001
                pass

    async def _after(self, c: Client, req: Tuple[str, Dict[str, Any]], msg: Dict[str, Any]) -> Dict[str, Any]:
        method, params = req
        res = msg.get("result") or {}
        if method == "Target.createBrowserContext" and res.get("browserContextId"):
            await self._adopt_context(c, res["browserContextId"])
        elif method == "Target.createTarget" and res.get("targetId"):
            c.targets.add(res["targetId"])
            t = self.targets.setdefault(res["targetId"], {"ctx": params.get("browserContextId"), "type": "page",
                                                          "born": time.monotonic()})
            t["ctx"] = t.get("ctx") or params.get("browserContextId")
        elif method == "Target.disposeBrowserContext":
            ctx = params.get("browserContextId")
            c.contexts.discard(ctx)
            self.ctx_owner.pop(ctx, None)
            if ctx == c.implicit_ctx:
                c.implicit_ctx = ""
        elif method == "Target.getBrowserContexts":
            msg = dict(msg, result=dict(res, browserContextIds=[x for x in res.get("browserContextIds", [])
                                                                if x in c.contexts]))
        elif method == "Target.attachToTarget":
            c.targets.add(params.get("targetId"))
        return msg


def _harden() -> None:
    """Chromium runs as the same user: make this process's /proc entries (environ: the token and the
    egress secret) unreadable to it, and keep core dumps off."""
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ImportError, ValueError, OSError):
        log.warning("could not disable core dumps")
    try:
        import ctypes
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)       # PR_SET_DUMPABLE = 0
    except Exception:  # noqa: BLE001
        log.warning("could not clear the dumpable flag")


async def _main() -> int:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    if not enabled():
        print(f"browser-crawler: {FLAG} is not 1: the external-crawler CDP endpoint is off, nothing listens.",
              file=sys.stderr, flush=True)
        return 0
    why = refusals()
    if why:
        for w in why:
            print(f"browser-crawler: refusing to start: {w}", file=sys.stderr, flush=True)
        return 2
    _harden()
    cfg = Config.from_env()
    if not cfg.proxy_secret:
        log.warning("BROWSER_PROXY_SECRET is not set: browser-egress will answer 407 unless it allows anonymous clients")
    front = await Front(cfg).start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass
    await stop.wait()
    await front.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
