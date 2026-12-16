# SPDX-License-Identifier: MPL-2.0
"""Frames of the Live Brain View demo (SPEC section 221). Runs INSIDE the browser-agent image, no network.

Serves eri-brain-dashboard/ from localhost, stubs every /api/ call (synthetic, empty), opens the Grafo tab, switches the
Live layer to its DEMO source and steps a fake browser clock so the demo plays frame by frame, deterministically.
Usage: capture_live.py REPO_DIR OUT_DIR [START_MS] [DURATION_MS] [FPS]
"""
import asyncio, functools, http.server, json, sys, threading
from pathlib import Path
from playwright.async_api import async_playwright

repo, out = Path(sys.argv[1]), Path(sys.argv[2])
start_ms = int(sys.argv[3]) if len(sys.argv) > 3 else 0
dur_ms = int(sys.argv[4]) if len(sys.argv) > 4 else 10000
fps = float(sys.argv[5]) if len(sys.argv) > 5 else 12.5
W, H = 1440, 860          # captured wide, then scaled to 720 px by assemble.py

HEADLINE = "The assistant's memory lighting up while it answers"   # always on screen
CAPTIONS = [  # (from ms, text): the small line under the headline, what to notice at that moment
    (0, "Listening: nothing recalled yet"),
    (1400, "Recalled memories light up the nodes they live in"),
    (2300, "A tool call runs: a particle travels to its tool"),
    (3100, "A sub-agent opens an arc, and recalls its own memories"),
    (4700, "Prompt cache: measured, not guessed (warm)"),
    (8000, "Engineer view: every number behind the glow"),
    (8900, "A cold cache stays visibly cold: it is measured, not guessed"),
    (9600, "A failing tool is shown as failing"),
]


def serve():
    class Q(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a, **k): pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=str(repo / "eri-brain-dashboard")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}"


SNAP = {"nodes": [{"id": f"s{i}", "label": f"Node {i}", "type": "Topic", "cluster": i % 5, "count": 3} for i in range(12)],
        "links": [{"source": f"s{i}", "target": f"s{(i + 1) % 12}", "weight": 1} for i in range(12)]}

CAP_JS = """([h, t]) => { let c = document.getElementById('gif-cap');
  if (!c) { c = document.createElement('div'); c.id = 'gif-cap';
    c.style.cssText = 'position:absolute;left:0;right:0;bottom:0;z-index:99999;padding:26px 22px 12px;font:600 15px system-ui,sans-serif;color:#d1d5db;background:linear-gradient(transparent,rgba(0,0,0,.82) 45%);text-align:center;letter-spacing:.2px';
    document.getElementById('graph-container').appendChild(c); }
  c.innerHTML = '<div style="font:700 24px system-ui,sans-serif;color:#fff;margin-bottom:3px"></div><div></div>';
  c.children[0].textContent = h; c.children[1].textContent = t; }"""


async def main():
    out.mkdir(parents=True, exist_ok=True)
    base = serve()
    async with async_playwright() as p:
        br = await p.chromium.launch(args=["--no-sandbox"])
        ctx = await br.new_context(viewport={"width": W, "height": H}, device_scale_factor=1, color_scheme="dark")
        await ctx.add_init_script("""try{localStorage.setItem('sb-user','owner');localStorage.setItem('sb-tab','grafo');
          localStorage.setItem('sb-theme','dark');localStorage.setItem('sb-lang','en')}catch(e){}""")

        async def stub(route):
            u = route.request.url
            if u.startswith(base + "/api/"):
                body = SNAP if "/graph/snapshot" in u else {}
                return await route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
            if not u.startswith(base):
                return await route.abort()           # belt and braces: nothing leaves localhost
            return await route.continue_()
        await ctx.route("**/*", stub)
        page = await ctx.new_page()
        await page.clock.install(time=0)
        await page.clock.pause_at(1000)       # from here on the clock moves only when run_for() says so
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        await page.goto(base + "/index.html")
        await page.clock.run_for(1500)
        await page.click("[data-mode=full]"); await page.clock.run_for(800)
        await page.wait_for_selector("#btn-live", timeout=8000)
        await page.click("#btn-live"); await page.clock.run_for(300)
        await page.click("[data-live-src=demo]")
        await page.clock.run_for(int(start_ms) or 50)
        n = int(dur_ms / 1000 * fps); step = 1000 / fps; t = start_ms; eng = False
        box = await page.locator('#graph-container').bounding_box()
        for i in range(n):
            if t >= 8000 and not eng:
                await page.click("[data-live-density=eng]"); eng = True
            cap = [c for ms, c in CAPTIONS if ms <= t][-1]
            await page.evaluate(CAP_JS, [HEADLINE, cap])
            await page.screenshot(path=str(out / f"f{i:04d}.png"), clip=box)
            await page.clock.run_for(int(round(step))); t += step
        (out / "errors.txt").write_text("\n".join(errs))
        await br.close()
    print("frames", n, "errors", len(errs))

asyncio.run(main())
