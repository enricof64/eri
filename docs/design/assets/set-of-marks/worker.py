"""Container side of the experiment (Playwright + the real browser_agent.snapshot script, no network:
pages are served from localhost by http.server). Subcommands:
  prepare OUT   -> per task: plain.png, marks.json, dom.json (what the snapshot sees), canvas info
  act IN OUT    -> run the answers (xy / mark / dom / cell) and read window.__result
  oracle OUT    -> upper bound: click every task's target mark point in 3 viewports (no model)
"""
import asyncio, json, sys, threading, http.server, functools, os
from pathlib import Path
sys.path.insert(0, "/app")
from playwright.async_api import async_playwright
from browser_agent.snapshot import SNAPSHOT_JS
import mark

HERE = Path(__file__).parent
TASKS = json.loads((HERE / "tasks.json").read_text())
VIEWS = {"desktop": dict(viewport={"width": 1280, "height": 800}, device_scale_factor=1),
         "dpr2": dict(viewport={"width": 1280, "height": 800}, device_scale_factor=2),
         "mobile": dict(viewport={"width": 390, "height": 844}, device_scale_factor=3, is_mobile=True, has_touch=True)}


def serve():
    class Q(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a, **k): pass
    h = functools.partial(Q, directory=str(HERE / "pages"))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}/"


async def dom_snapshot(page, attr):
    els, n = [], 1
    for i, fr in enumerate(page.frames[:12]):
        r = await fr.evaluate(SNAPSHOT_JS, {"attr": attr, "start": n, "maxEls": 60, "textChars": 800 if i == 0 else 0,
                                            "textOffset": 0, "find": ""})
        for e in r["elements"]:
            e["frame"] = i; els.append(e)
        n = r["next"]
        if i == 0:
            text = r["text"]
    return {"elements": els, "text": text}


async def opened(ctx_kw, br, base, task):
    ctx = await br.new_context(**ctx_kw)
    page = await ctx.new_page()
    await page.goto(base + task["page"]); await page.wait_for_timeout(250)
    return ctx, page


async def main():
    mode = sys.argv[1]; base = serve()
    async with async_playwright() as pw:
        br = await pw.chromium.launch()  # no proxy: only localhost is ever requested
        if mode == "prepare":
            out = Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
            for t in TASKS:
                ctx, page = await opened(VIEWS["desktop"], br, base, t)
                d = out / t["id"]; d.mkdir(exist_ok=True)
                (d / "plain.png").write_bytes(await page.screenshot(type="png"))
                m = await mark.collect(page)
                (d / "marks.json").write_text(json.dumps(m))
                dom = await dom_snapshot(page, "data-eri-x")
                (d / "dom.json").write_text(json.dumps(dom))
                await ctx.close()
        elif mode == "act":
            ans = json.loads(Path(sys.argv[2]).read_text()); res = {}
            for t in TASKS:
                for cond, a in ans.get(t["id"], {}).items():
                    ctx, page = await opened(VIEWS["desktop"], br, base, t)
                    try:
                        if a["kind"] == "xy":
                            await page.mouse.click(a["x"], a["y"])
                        elif a["kind"] == "mark":
                            m = await mark.collect(page); mk = {x["n"]: x for x in m["marks"]}.get(a["n"])
                            if mk is None: raise ValueError("no such mark")
                            await page.mouse.click(*mk["pt"])
                        elif a["kind"] == "dom":
                            await dom_snapshot(page, "data-eri-x")
                            for fr in page.frames:
                                loc = fr.locator(f'[data-eri-x="{a["ref"]}"]')
                                if await loc.count():
                                    await loc.first.click(timeout=3000); break
                            else: raise ValueError("no such ref")
                        await page.wait_for_timeout(150)
                        got = await page.evaluate("window.__result")
                        res.setdefault(t["id"], {})[cond] = {"got": got, "ok": got == t["expect"]}
                    except Exception as e:
                        res.setdefault(t["id"], {})[cond] = {"got": None, "ok": False, "err": str(e).split("\n")[0][:120]}
                    await ctx.close()
            Path(sys.argv[3]).write_text(json.dumps(res, indent=1))
        elif mode == "oracle":
            res = {}
            for vname, kw in VIEWS.items():
                for t in TASKS:
                    ctx, page = await opened(kw, br, base, t)
                    m = await mark.collect(page)
                    r = {"marks": len(m["marks"])}
                    # oracle target = the mark whose click yields the expected result: try them all
                    hit = None
                    for mk in m["marks"]:
                        c2, p2 = await opened(kw, br, base, t)
                        m2 = await mark.collect(p2)
                        mm = {x["n"]: x for x in m2["marks"]}.get(mk["n"])
                        if mm:
                            await p2.mouse.click(*mm["pt"]); await p2.wait_for_timeout(80)
                            if await p2.evaluate("window.__result") == t["expect"]: hit = mk["n"]
                        await c2.close()
                        if hit: break
                    r["target_is_a_mark"] = hit is not None
                    res.setdefault(vname, {})[t["id"]] = r
                    await ctx.close()
            Path(sys.argv[2]).write_text(json.dumps(res, indent=1))
        await br.close()

asyncio.run(main())
