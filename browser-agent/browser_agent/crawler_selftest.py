# SPDX-License-Identifier: MPL-2.0
"""End-to-end self-test of the external-crawler CDP endpoint (SPEC §953), no network.

    python -m browser_agent.crawler_selftest

The real Chromium of the image behind the real front, a raw CDP client (as an external crawler
would be), the fixture site on 127.0.0.1 (allowed explicitly) and the in-process egress proxy
WITH a secret, so the relay's `Proxy-Authorization` is exercised as in production. Checks: the
token and the Origin refusal, the lazy start, a page read through the egress proxy, private
addresses refused by the proxy, the policy refusals (per-context proxy, file:, Browser.*, file
upload, foreign targets and contexts), downloads denied, the egress proxy down = no page (no
direct path), the page lifetime cap, the idle stop that deletes the profile directory, and no
URL nor token in the logs. One line per step; exit code 1 on any failure. Used by the image
smoke test in CI.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from typing import Any, Dict, List, Optional

from . import fixture
from .crawler_cdp import Config, Front
from .proxy import EgressProxy


class Cdp:
    """A tiny CDP client over one WebSocket (flat sessions)."""

    def __init__(self, ws: Any):
        self.ws = ws
        self.seq = 0
        self.events: List[Dict[str, Any]] = []
        self._wait: Dict[int, asyncio.Future] = {}
        self._task = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                fut = self._wait.pop(msg["id"], None) if "id" in msg else None
                if fut is not None:
                    fut.set_result(msg)
                elif "method" in msg:
                    self.events.append(msg)
        except Exception:  # noqa: BLE001
            pass

    async def send(self, method: str, params: Optional[Dict[str, Any]] = None, session: str = "",
                   timeout: float = 20.0) -> Dict[str, Any]:
        self.seq += 1
        msg: Dict[str, Any] = {"id": self.seq, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        fut = asyncio.get_running_loop().create_future()
        self._wait[self.seq] = fut
        await self.ws.send(json.dumps(msg))
        return await asyncio.wait_for(fut, timeout)

    async def close(self) -> None:
        self._task.cancel()
        await self.ws.close()


class _Grab(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: List[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def _get(url: str) -> tuple:
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, ""


async def _page(c: Cdp, ctx: str) -> tuple:
    r = await c.send("Target.createTarget", {"url": "about:blank", "browserContextId": ctx})
    tid = r["result"]["targetId"]
    a = await c.send("Target.attachToTarget", {"targetId": tid, "flatten": True})
    sid = a["result"]["sessionId"]
    await c.send("Page.enable", session=sid)
    return tid, sid


async def _goto(c: Cdp, sid: str, url: str, settle: float = 0.0) -> Dict[str, Any]:
    r = await c.send("Page.navigate", {"url": url}, session=sid)
    for _ in range(60):
        st = await c.send("Runtime.evaluate", {"expression": "document.readyState", "returnByValue": True},
                          session=sid)
        if (st.get("result", {}).get("result") or {}).get("value") == "complete":
            break
        await asyncio.sleep(0.1)
    if settle:
        await asyncio.sleep(settle)
    return r


async def _title(c: Cdp, sid: str) -> str:
    r = await c.send("Runtime.evaluate", {"expression": "document.title", "returnByValue": True}, session=sid)
    return str((r.get("result", {}).get("result") or {}).get("value") or "")


async def run() -> int:
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidStatus

    srv, base = fixture.serve()
    os.environ["BROWSER_ALLOWED_HOSTS"] = "127.0.0.1"
    os.environ["BROWSER_ALLOWED_PRIVATE_PORTS"] = base.rsplit(":", 1)[1]
    secret = "selftest-" + os.urandom(8).hex()
    token = "crawler-selftest-" + os.urandom(16).hex()
    proxy = await EgressProxy("127.0.0.1", 0, secret=secret).start()
    grab = _Grab()
    logging.getLogger().addHandler(grab)
    logging.getLogger().setLevel(logging.DEBUG)
    cfg = Config(token=token, proxy_url=proxy.url, proxy_secret=secret, listen="127.0.0.1", port=0,
                 idle_s=5, page_timeout_s=6, max_pages=4, max_contexts=4)
    front = await Front(cfg).start()
    ws_url = f"ws://127.0.0.1:{front.port}/?token={token}"
    fails = 0
    t_all = time.perf_counter()

    def step(name: str, ok: bool, t0: float, extra: str = "") -> None:
        nonlocal fails
        fails += 0 if ok else 1
        print(f"{'ok  ' if ok else 'FAIL'} {name:<40} {1000 * (time.perf_counter() - t0):7.0f} ms {extra}")

    def err(r: Dict[str, Any]) -> bool:
        return "error" in r and "crawler policy" in r["error"].get("message", "")

    c1 = c2 = None
    try:
        t0 = time.perf_counter()
        try:
            await connect(f"ws://127.0.0.1:{front.port}/?token=wrong")
            step("bad token refused", False, t0)
        except InvalidStatus as e:
            step("bad token refused", e.response.status_code == 401, t0)
        t0 = time.perf_counter()
        try:
            await connect(ws_url, origin="http://evil.example")
            step("browser Origin refused", False, t0)
        except InvalidStatus as e:
            step("browser Origin refused", e.response.status_code == 403, t0)

        t0 = time.perf_counter()
        health = await asyncio.to_thread(_get, f"http://127.0.0.1:{front.port}/health")
        ver = await asyncio.to_thread(_get, f"http://127.0.0.1:{front.port}/json/version?token={token}")
        nover = await asyncio.to_thread(_get, f"http://127.0.0.1:{front.port}/json/version")
        listing = await asyncio.to_thread(_get, f"http://127.0.0.1:{front.port}/json/list?token={token}")
        step("HTTP: /health open, /json/version gated", health[0] == 200 and json.loads(health[1])["chromium"] is False
             and ver[0] == 200 and json.loads(ver[1])["webSocketDebuggerUrl"].endswith(f"?token={token}")
             and nover[0] == 401 and listing[0] == 404 and not front.chrome_running, t0)

        t0 = time.perf_counter()
        c1 = Cdp(await connect(ws_url, max_size=64 * 1024 * 1024))
        await asyncio.sleep(0.5)
        step("lazy: no Chromium after handshake", not front.chrome_running, t0)
        t0 = time.perf_counter()
        v = await c1.send("Browser.getVersion")
        step("Chromium started on first message", front.chrome_running and "product" in v.get("result", {}), t0,
             v.get("result", {}).get("product", ""))

        t0 = time.perf_counter()
        r = await c1.send("Target.createBrowserContext", {"proxyServer": "direct://"})
        step("per-context proxy refused", err(r), t0)
        r = await c1.send("Target.createBrowserContext", {})
        ctx = r["result"]["browserContextId"]
        r = await c1.send("Target.createTarget", {"url": "file:///etc/passwd", "browserContextId": ctx})
        step("file: target refused", err(r), t0)

        t0 = time.perf_counter()
        tid, sid = await _page(c1, ctx)
        await _goto(c1, sid, base + "/")
        step("page read through the egress proxy", await _title(c1, sid) == "Acme Test Site", t0)

        t0 = time.perf_counter()
        r = await c1.send("Page.navigate", {"url": "file:///etc/passwd"}, session=sid)
        step("file: navigation refused", err(r), t0)
        t0 = time.perf_counter()
        await _goto(c1, sid, f"http://{fixture.LAN_IP}/")
        step("private address refused by egress", bool(proxy.last_refusal(fixture.LAN_IP)), t0)
        t0 = time.perf_counter()
        await _goto(c1, sid, base + "/leak", settle=0.5)
        refused = {h for h, _ in proxy.refused}
        step("private subresources refused", {fixture.LAN_IP, fixture.META_IP} <= refused, t0)

        t0 = time.perf_counter()
        checks = [await c1.send("Browser.close"), await c1.send("Target.getTargets"),
                  await c1.send("Storage.getCookies"), await c1.send("Runtime.evaluate", {"expression": "1"}),
                  await c1.send("DOM.setFileInputFiles", {"files": ["/etc/passwd"], "nodeId": 1}, session=sid),
                  await c1.send("Page.setDownloadBehavior", {"behavior": "allow", "downloadPath": "/tmp"}, session=sid),
                  await c1.send("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False,
                                                         "flatten": True}),
                  await c1.send("Network.loadNetworkResource", {"url": "file:///etc/passwd"}, session=sid)]
        step("management/file/download methods refused", all(err(x) for x in checks), t0, f"{len(checks)} calls")

        t0 = time.perf_counter()
        await _goto(c1, sid, base + "/file.pdf", settle=1.0)
        saved = [f for _r, _d, fs in os.walk(front.chrome.udd) for f in fs if "listino" in f]
        step("download not saved", not saved, t0)

        t0 = time.perf_counter()
        c2 = Cdp(await connect(ws_url, max_size=64 * 1024 * 1024))
        await c2.send("Target.setDiscoverTargets", {"discover": True})
        foreign = [await c2.send("Target.attachToTarget", {"targetId": tid, "flatten": True}),
                   await c2.send("Target.closeTarget", {"targetId": tid}),
                   await c2.send("Target.createTarget", {"url": "about:blank", "browserContextId": ctx}),
                   await c2.send("Target.disposeBrowserContext", {"browserContextId": ctx})]
        listed = await c2.send("Target.getBrowserContexts")
        await asyncio.sleep(0.3)
        seen = {(e.get("params") or {}).get("targetInfo", {}).get("targetId") for e in c2.events}
        step("other client's target/context refused", all(err(x) for x in foreign)
             and listed["result"]["browserContextIds"] == [] and tid not in seen, t0)
        t0 = time.perf_counter()
        r = await c2.send("Target.createTarget", {"url": "about:blank"})
        t2 = r.get("result", {}).get("targetId", "")
        step("implicit context for a bare createTarget", bool(t2) and front.owner_of(t2) in front.ctx_owner, t0)

        t0 = time.perf_counter()
        await _goto(c1, sid, base + "/search")
        before = await _title(c1, sid)
        await proxy.close()
        await _goto(c1, sid, base + "/form", settle=0.5)
        step("egress down: no direct navigation", before == "Cerca - Acme" and await _title(c1, sid) != "Contatti - Acme",
             t0)

        t0 = time.perf_counter()
        for _ in range(100):
            if tid not in front.targets:
                break
            await asyncio.sleep(0.1)
        step("page closed at its lifetime cap", tid not in front.targets, t0)

        t0 = time.perf_counter()
        udd = front.chrome.udd if front.chrome else ""
        await c1.close()
        await c2.close()
        c1 = c2 = None
        for _ in range(150):
            if front.chrome is None and not (udd and os.path.exists(udd)):
                break
            await asyncio.sleep(0.1)
        step("idle: Chromium stopped, profile deleted", not front.chrome_running and bool(udd)
             and not os.path.exists(udd), t0, f"udd={'kept' if udd and os.path.exists(udd) else 'gone'}")

        t0 = time.perf_counter()
        leaked = [ln for ln in grab.lines if token in ln or base in ln or "/etc/passwd" in ln or fixture.LAN_IP in ln
                  and "egress refused" not in ln]
        step("no URL nor token in the crawler logs", not leaked, t0, f"{len(grab.lines)} lines")
    except Exception as e:  # noqa: BLE001
        print(f"FAIL unexpected {type(e).__name__}: {e}")
        fails += 1
    finally:
        for c in (c1, c2):
            if c is not None:
                try:
                    await c.close()
                except Exception:  # noqa: BLE001
                    pass
        await front.close()
        await proxy.close()
        srv.shutdown()
        logging.getLogger().removeHandler(grab)
    print(f"{'ok' if not fails else 'FAILED'}: total {1000 * (time.perf_counter() - t_all):.0f} ms")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
