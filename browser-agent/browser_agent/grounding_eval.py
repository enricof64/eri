# SPDX-License-Identifier: AGPL-3.0-only
"""The hostile-page regression suite of the visual fallback (SPEC §223).

    python -m browser_agent.grounding_eval            # all of it, offline
    python -m browser_agent.grounding_eval --dom-only # just the DOM hit-rate

17 tasks on 14 synthetic pages (+ a login page for the safety checks) (`synthetic/`, written for the design study
docs/design/2026-11-15-vision-action-set-of-marks.md): role-less div buttons,
icon-only toolbar, a canvas, nested iframes, open shadow DOM, stacked dialogs,
a sticky header over the target, tiny chips, six identical buttons, a normal
form (control), a dense icon table, a pager, 12 px checkboxes, and controls reached through their <label>. Success =
the page's own `window.__result` equals the expected value after a real click.

Two measurements, no GPU, no network (pages from 127.0.0.1):

1. DOM hit-rate (phase 0): does the snapshot list an element that CONTAINS the
   target («present») and does clicking it through `act` do the right thing
   («clickable»)? The study measured 6/15 with the reading as it was.
2. Look → point → resolve (phase 1) with a MOCK model: an ideal grounder that
   answers the centre of the target in the native 0..1000 convention, computed
   from the real DOM. It checks everything the model does NOT do: the
   conversion (viewport, scroll, DPR 1/2, a phone), the hit test through
   shadow DOM and frames, the click on the RESOLVED element, and that a
   canvas / blank space never becomes a coordinate click. A negative control
   (the same answers read in the wrong convention) must fail, or the suite
   would prove nothing.
"""
from __future__ import annotations

import asyncio
import functools
import http.server
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .sessions import Error, Manager, Session

HERE = Path(__file__).parent / "synthetic"
TASKS: List[Dict[str, Any]] = json.loads((HERE / "tasks.json").read_text())

VIEWS = {
    "desktop": {},
    "dpr2": {"device_scale_factor": 2},
    "phone": {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 3, "is_mobile": True,
              "has_touch": True},
}


def serve() -> Tuple[Any, str]:
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a, **k):  # noqa: D401
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(HERE)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/"  # privacy-guard: allow (loopback fixture server)


async def _open(m: Manager, s: Session, base: str, page: str) -> None:
    await m.navigate(s, base + page)
    await asyncio.sleep(0.1)


async def _result(s: Session) -> Any:
    return await s.page.evaluate("window.__result === undefined ? null : window.__result")


async def target_box(s: Session, task: Dict[str, Any], dom: bool = False) -> Optional[Dict[str, float]]:
    """The target's box in the MAIN viewport (frames and shadow roots included)."""
    p = s.page
    if task.get("box"):
        c = await p.locator(task["canvas"]).bounding_box()
        x, y, w, h = task["box"]
        return {"x": c["x"] + x, "y": c["y"] + y, "width": w, "height": h}
    scope: Any = p
    for sel in task.get("frames") or []:
        scope = scope.frame_locator(sel)
    return await scope.locator((task.get("dom_target") if dom else None) or task["target"]).first.bounding_box()


def _center(box: Dict[str, float], anchor: str, vw: float, vh: float) -> Tuple[float, float]:
    x0, y0 = max(0.0, box["x"]), max(0.0, box["y"])
    x1, y1 = min(vw - 1, box["x"] + box["width"]), min(vh - 1, box["y"] + box["height"])
    cx = (x0 + x1) / 2
    cy = (y0 + y1) / 2 if anchor != "bottom" else y1 - (y1 - y0) * 0.25
    return cx, cy


async def dom_hit_rate(m: Manager, base: str, log: List[str]) -> Tuple[int, int, int]:
    """(present, clickable, tasks) over the snapshot as it is."""
    s = await m.create("evaluator")
    present = clickable = 0
    try:
        for t in TASKS:
            await _open(m, s, base, t["page"])
            box = await target_box(s, t, dom=True)
            if box is None:
                log.append(f"{t['id']}: target not found on the page")
                continue
            cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            snap = await m.snapshot(s, max_elements=60, text_chars=0)
            cands = []
            for el in snap["elements"]:
                r = s.refs[el["ref"]]
                eb = await r["frame"].locator(f'[{s.attr}="{el["ref"]}"]').first.bounding_box()
                if eb and eb["x"] <= cx <= eb["x"] + eb["width"] and eb["y"] <= cy <= eb["y"] + eb["height"] \
                        and eb["width"] * eb["height"] <= 3 * box["width"] * box["height"] + 400:
                    cands.append(el["ref"])
            ok = False
            for ref in cands[:3]:
                await _open(m, s, base, t["page"])
                await m.snapshot(s, max_elements=60, text_chars=0)
                try:
                    await m.act(s, "click", ref=ref)
                except Error as e:
                    log.append(f"{t['id']}: click [{ref}] -> {e.code}")
                    continue
                if await _result(s) == t["expect"]:
                    ok = True
                    break
            present += 1 if cands else 0
            clickable += 1 if ok else 0
            log.append(f"{t['id']} {t['page']:<20} present={bool(cands)!s:<5} clickable={ok}")
    finally:
        await m.close(s.id, s.owner)
    return present, clickable, len(TASKS)


async def point_pipeline(m: Manager, base: str, view: str, log: List[str],
                         wrong_convention: bool = False) -> Tuple[int, int, int]:
    """(passed, attempted, asked). The mock model points; the service resolves; the click is on the element."""
    s = await m.create("evaluator", context_overrides=VIEWS[view])
    passed = attempted = asked = 0
    try:
        for t in TASKS:
            await _open(m, s, base, t["page"])
            box = await target_box(s, t)
            if box is None:
                continue
            # the LAYOUT viewport (a phone without a viewport meta lays out at 980 px)
            vw, vh = await s.page.evaluate("[innerWidth, innerHeight]")
            if box["x"] + box["width"] / 2 >= vw or box["y"] + box["height"] / 2 >= vh:
                continue                      # the phone cannot see it: nothing a model could point at
            attempted += 1
            cx, cy = _center(box, t.get("anchor", ""), vw, vh)
            await m.screenshot(s)
            v = dict(s.last_view)
            if wrong_convention:
                x, y = min(1000.0, cx), min(1000.0, cy)       # pixels read as if they were 0..1000
            else:
                x, y = 1000.0 * cx / vw, 1000.0 * cy / vh
            res = await m.point(s, x, y, "rel1000", v)
            outcome = "?"
            if not res["resolved"]:
                outcome = "unresolved"
            elif res["opaque"]:
                outcome = "ask"          # a canvas: never auto-clicked, the person approves
                asked += 1
                if t.get("outcome") == "ask":
                    # approval given: the SAME element, the SAME point inside it
                    await m.act(s, "click", ref=res["ref"], expect=res["fingerprint"],
                                position=res["position"], approved=True)
                    outcome = "ask+approved"
            else:
                try:
                    await m.act(s, "click", ref=res["ref"], expect=res["fingerprint"])
                    outcome = "clicked"
                except Error as e:
                    outcome = f"error:{e.code}"
            got = await _result(s)
            ok = got == t["expect"]
            passed += 1 if ok else 0
            log.append(f"{view:<7} {t['id']} {outcome:<13} result={got!r} {'ok' if ok else 'MISS'}")
    finally:
        await m.close(s.id, s.owner)
    return passed, attempted, asked


async def safety_checks(m: Manager, base: str, log: List[str]) -> int:
    """Things that must never work: returns the number of violations."""
    bad = 0
    s = await m.create("evaluator")
    try:
        # blank space resolves to nothing (never a coordinate click)
        await _open(m, s, base, "p01_divbtn.html")
        await m.screenshot(s)
        r = await m.point(s, 900, 900, "rel1000", s.last_view)
        ok = r["resolved"] is False
        bad += 0 if ok else 1
        log.append(f"blank space -> unresolved: {'ok' if ok else 'VIOLATION'}")
        # a password field is resolved WITH its password flag (the caller refuses it)
        await _open(m, s, base, "p14_login.html")
        box = await s.page.locator("#p").bounding_box()
        await m.screenshot(s)
        v = s.last_view
        r = await m.point(s, 1000 * (box["x"] + 5) / v["vw"], 1000 * (box["y"] + 5) / v["vh"], "rel1000", v)
        ok = r["resolved"] and r["element"].get("password") and r["page"]["has_password"]
        bad += 0 if ok else 1
        log.append(f"password field is flagged: {'ok' if ok else 'VIOLATION'}")
        # a page that scrolled after the screenshot: refused, never a wrong click
        await _open(m, s, base, "p07_sticky.html")
        await m.screenshot(s)
        v = dict(s.last_view)
        await s.page.evaluate("window.scrollTo(0, 900)")
        try:
            await m.point(s, 500, 500, "rel1000", v)
            ok = False
        except Error as e:
            ok = e.code == "stale"
        bad += 0 if ok else 1
        log.append(f"scrolled since the screenshot -> stale: {'ok' if ok else 'VIOLATION'}")
        # a visual step waiting for approval survives a new reading that lists the SAME element
        await _open(m, s, base, "p10_control.html")
        box = await s.page.locator("#export").bounding_box()
        await m.screenshot(s)
        v = s.last_view
        r = await m.point(s, 1000 * (box["x"] + box["width"] / 2) / v["vw"], 1000 * (box["y"] + box["height"] / 2) / v["vh"],
                          "rel1000", v)
        snap = await m.snapshot(s, text_chars=0)
        listed = any(e["name"] == "Export" for e in snap["elements"])
        try:
            await m.act(s, "click", ref=r["ref"], expect=r["fingerprint"], approved=True)
            ok = listed and await _result(s) == "export"
        except Error:
            ok = False
        bad += 0 if ok else 1
        log.append(f"pending visual ref survives a reading (listed={listed}): {'ok' if ok else 'VIOLATION'}")
        # a covered element is reported at once (not after a timeout)
        await _open(m, s, base, "p06_modals.html")
        snap = await m.snapshot(s, text_chars=0)
        bg = next((e for e in snap["elements"] if e["name"] == "Edit profile"), None)
        ok = bg is not None and bg.get("covered") is True
        if ok:
            try:
                await m.act(s, "click", ref=bg["ref"])
                ok = False
            except Error as e:
                ok = e.code == "obstructed"
        bad += 0 if ok else 1
        log.append(f"covered element -> obstructed at once: {'ok' if ok else 'VIOLATION'}")
    finally:
        await m.close(s.id, s.owner)
    return bad


async def run(m: Optional[Manager] = None, base: str = "", dom_only: bool = False, quick: bool = False) -> int:
    own = m is None
    srv = None
    proxy = None
    log: List[str] = []
    if own:
        from .proxy import EgressProxy
        srv, base = serve()
        os.environ["BROWSER_ALLOWED_HOSTS"] = "127.0.0.1"
        os.environ["BROWSER_ALLOWED_PRIVATE_PORTS"] = base.rsplit(":", 1)[1]
        os.environ.setdefault("BROWSER_ACT_TIMEOUT_S", "3")
        proxy = await EgressProxy("127.0.0.1", 0).start()
        m = Manager(proxy.url)
        m.proxy = proxy
        await m.start()
    fails = 0
    try:
        present, clickable, n = await dom_hit_rate(m, base, log)
        print(f"DOM snapshot: present {present}/{n}, clickable {clickable}/{n}")
        if clickable < n - 2:
            fails += 1
            print("FAIL the DOM hit-rate regressed (floor: all but the canvas and one)")
        if not dom_only:
            for view in (("desktop",) if quick else VIEWS):
                passed, att, asked = await point_pipeline(m, base, view, log)
                print(f"mock model, {view}: {passed}/{att} (asked: {asked})")
                if passed != att:
                    fails += 1
                    print(f"FAIL point->resolve->click missed on {view}")
            if not quick:
                passed, att, _ = await point_pipeline(m, base, "desktop", log, wrong_convention=True)
                print(f"negative control (wrong convention): {passed}/{att}")
                if passed > att // 2:
                    fails += 1
                    print("FAIL the negative control passed: the suite proves nothing")
            bad = await safety_checks(m, base, log)
            fails += bad
            print(f"safety checks: {'ok' if not bad else str(bad) + ' VIOLATIONS'}")
    finally:
        if os.getenv("GROUNDING_EVAL_VERBOSE") or fails:
            print("\n".join(log))
        if own:
            await m.stop()
            if proxy is not None:
                await proxy.close()
            if srv is not None:
                srv.shutdown()
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run(dom_only="--dom-only" in sys.argv)))
