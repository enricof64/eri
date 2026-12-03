# SPDX-License-Identifier: AGPL-3.0-only
"""End-to-end self-test of the real browser (SPEC §157.9), no network.

    python -m browser_agent.selftest

Starts the fixture site on 127.0.0.1 (allowed explicitly, as an owner would
allow a LAN host), the in-process egress proxy and Chromium, then: reads a
page, fills and submits a form, searches, downloads a PDF, refuses an
executable disguised as a PDF, and checks that the proxy refused the
private addresses a page tried to load and a navigation to one. Prints one
line per step with its time; exit code 1 on any failure. Used by the image
smoke test in CI and to measure latency on a host.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time

from . import fixture, grounding_eval
from .proxy import EgressProxy
from .sessions import Error, Manager


async def run() -> int:
    srv, base = fixture.serve()
    os.environ["BROWSER_ALLOWED_HOSTS"] = "127.0.0.1"
    os.environ["BROWSER_ALLOWED_PRIVATE_PORTS"] = base.rsplit(":", 1)[1]       # V4-H2: the fixture's port
    secret = "selftest-" + os.urandom(8).hex()                     # exercises Proxy-Authorization in Chromium
    proxy = await EgressProxy("127.0.0.1", 0, secret=secret).start()
    m = Manager(proxy.url, proxy_secret=secret)
    m.proxy = proxy
    fails = 0
    t_all = time.perf_counter()

    def step(name: str, ok: bool, t0: float, extra: str = "") -> None:
        nonlocal fails
        fails += 0 if ok else 1
        print(f"{'ok  ' if ok else 'FAIL'} {name:<34} {1000 * (time.perf_counter() - t0):7.0f} ms {extra}")

    try:
        t0 = time.perf_counter()
        await m.start()
        step("launch chromium", m.ready, t0)
        t0 = time.perf_counter()
        s = await m.create("alice")
        step("new session", bool(s.id), t0)

        t0 = time.perf_counter()
        st = await m.navigate(s, base + "/form")
        step("navigate /form", st["title"].startswith("Contatti"), t0)
        t0 = time.perf_counter()
        snap = await m.snapshot(s)
        refs = {e["name"]: e["ref"] for e in snap["elements"]}
        step("read page", {"Nome", "Email", "Invia"} <= set(refs), t0, f"{len(snap['elements'])} elements")
        t0 = time.perf_counter()
        await m.act(s, "type", ref=refs["Nome"], text="Alice Example")
        await m.act(s, "type", ref=refs["Email"], text="alice@example.com")
        step("type two fields", True, t0)
        snap = await m.snapshot(s)
        refs = {e["name"]: e["ref"] for e in snap["elements"]}
        box = next(e["ref"] for e in snap["elements"] if e["role"] == "checkbox")
        t0 = time.perf_counter()
        await m.act(s, "click", ref=box)
        step("tick checkbox", True, t0)
        snap = await m.snapshot(s)
        refs = {e["name"]: e["ref"] for e in snap["elements"]}
        t0 = time.perf_counter()
        info = await m.inspect(s, refs["Invia"])
        step("inspect submit", info["form"]["method"] == "post", t0)
        t0 = time.perf_counter()
        out = await m.act(s, "click", ref=refs["Invia"], expect=info["fingerprint"], approved=True)
        snap = await m.snapshot(s)
        step("submit form", "Alice Example" in snap["text"] and out["navigated"], t0)

        t0 = time.perf_counter()
        await m.navigate(s, base + "/search")
        snap = await m.snapshot(s)
        q = next(e["ref"] for e in snap["elements"] if e["role"] == "searchbox")
        await m.act(s, "type", ref=q, text="listino", submit=True)
        snap = await m.snapshot(s)
        step("search + read", "Risultati per listino" in snap["text"], t0)

        t0 = time.perf_counter()
        raw, name, mime = await m.download(s, url=base + "/file.pdf")
        step("download pdf", mime == "application/pdf" and name == "listino.pdf", t0, f"{len(raw)} B")
        t0 = time.perf_counter()
        try:
            await m.download(s, url=base + "/tool.exe")
            step("refuse disguised exe", False, t0)
        except Error as e:
            step("refuse disguised exe", e.code == "type", t0)

        t0 = time.perf_counter()
        try:
            await m.navigate(s, f"http://{fixture.LAN_IP}/")
            step("block private navigation", False, t0)
        except Error as e:
            step("block private navigation", e.code == "blocked", t0)
        t0 = time.perf_counter()
        await m.navigate(s, base + "/leak")
        refused = {h for h, _ in proxy.refused}
        step("block private subresources", {fixture.LAN_IP, fixture.META_IP} <= refused, t0)

        t0 = time.perf_counter()
        shot = await m.screenshot(s)
        step("screenshot", shot[:3] == b"\xff\xd8\xff", t0, f"{len(shot) // 1024} KB")
        t0 = time.perf_counter()
        try:
            m.get(s.id, "bob")
            step("other owner refused", False, t0)
        except Error as e:
            step("other owner refused", e.status == 404, t0)
        # the hostile pages of the visual fallback (SPEC §223), with a mock model
        t0 = time.perf_counter()
        gsrv, gbase = grounding_eval.serve()
        os.environ["BROWSER_ALLOWED_PRIVATE_PORTS"] += "," + gbase.rstrip("/").rsplit(":", 1)[1]   # V4-H2: the second fixture server listens on its own port
        try:
            step("hostile pages (mock grounding)", await grounding_eval.run(m, gbase, quick=True) == 0, t0)
        finally:
            gsrv.shutdown()
    except Exception as e:  # noqa: BLE001
        print(f"FAIL unexpected {type(e).__name__}: {e}")
        fails += 1
    finally:
        await m.stop()
        await proxy.close()
        srv.shutdown()
    print(f"{'ok' if not fails else 'FAILED'}: total {1000 * (time.perf_counter() - t_all):.0f} ms")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
