# SPDX-License-Identifier: AGPL-3.0-only
"""Frames of the browser agent's visual fallback (SPEC section 223): look -> point -> resolve -> click.
Runs INSIDE the browser-agent image, no network. REAL parts: the page (a synthetic hostile page of the design
experiment, icon-only buttons), the DOM read (browser_agent.snapshot.SNAPSHOT_JS with find=), the point conversion
(browser_agent.grounding.to_client, convention rel1000), the hit test (elementFromPoint) and the click (a real mouse
click, the page's own handler fires). ILLUSTRATIVE parts: the model's point is RECORDED, not generated (it is the centre
of the target, the point a model that answers correctly gives; the design doc measured 15/15), and the overlay.
Usage: capture_vision.py REPO_DIR OUT_DIR [FPS]
"""
import asyncio, functools, http.server, json, shutil, sys, tempfile, threading
from pathlib import Path
from playwright.async_api import async_playwright

repo, out = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(repo / "browser-agent"))   # the code of main, not the one baked in an older image
from browser_agent.snapshot import SNAPSHOT_JS
from browser_agent.grounding import to_client
fps = float(sys.argv[3]) if len(sys.argv) > 3 else 12.5
W, H, ZOOM = 720, 405, 1.7
PAGE = repo / "docs/design/assets/set-of-marks/pages/p02_icons.html"
TASK = "Click the trash-can (delete) icon"

OVERLAY_JS = r"""(cfg) => {
  const css = `
  #ov{position:fixed;inset:0;z-index:99999;pointer-events:none;font-family:system-ui,sans-serif}
  #ov .chips{position:absolute;left:16px;right:16px;top:12px;display:flex;gap:8px}
  #ov .chip{flex:1;padding:6px 8px;border-radius:8px;background:rgba(17,24,39,.78);color:#9ca3af;font:600 12px system-ui;border:2px solid transparent;transition:none}
  #ov .chip.on{color:#fff;background:#2f6fed;border-color:#93b4ff}
  #ov .chip.done{color:#d1fae5;background:rgba(6,95,70,.85)}
  #ov .task{position:absolute;left:16px;top:56px;font:600 14px system-ui;color:#111827;background:#fde68a;padding:4px 10px;border-radius:6px}
  #ov .cap{position:absolute;left:0;right:0;bottom:0;padding:26px 16px 12px;text-align:center;font:700 20px system-ui;color:#fff;background:linear-gradient(transparent,rgba(0,0,0,.85) 55%)}
  #ov .note{position:absolute;right:16px;bottom:64px;font:600 13px ui-monospace,monospace;color:#e5e7eb;background:rgba(17,24,39,.85);padding:6px 10px;border-radius:6px;text-align:left;white-space:pre}
  #ov .xh{position:absolute;width:0;height:0}
  #ov .xh i{position:absolute;background:#ef4444}
  #ov .xh .h{left:-26px;top:-1px;width:52px;height:3px}#ov .xh .v{top:-26px;left:-1px;height:52px;width:3px}
  #ov .xh b{position:absolute;left:-14px;top:-14px;width:28px;height:28px;border:3px solid #ef4444;border-radius:50%}
  #ov .xh u{position:absolute;left:14px;top:14px;text-decoration:none;font:700 13px ui-monospace,monospace;color:#fff;background:#ef4444;padding:2px 6px;border-radius:4px;white-space:nowrap}
  #ov .box{position:absolute;border:4px solid #10b981;border-radius:10px;box-shadow:0 0 0 4px rgba(16,185,129,.25)}
  #ov .box u{position:absolute;left:-4px;top:-30px;text-decoration:none;font:700 13px ui-monospace,monospace;color:#fff;background:#10b981;padding:2px 7px;border-radius:4px;white-space:nowrap}
  #ov .ring{position:absolute;border:4px solid #2f6fed;border-radius:50%;transform:translate(-50%,-50%)}
  #ov .toast{position:absolute;left:50%;top:70%;transform:translateX(-50%);background:#065f46;color:#fff;font:700 18px system-ui;padding:10px 18px;border-radius:10px;box-shadow:0 4px 18px rgba(0,0,0,.3)}
  `;
  const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);
  document.body.style.zoom = cfg.zoom; document.body.style.paddingTop = '60px';
  const ov = document.createElement('div'); ov.id = 'ov';
  ov.innerHTML = `<div class=chips>${['1  Read the page (DOM)','2  Look: model points','3  Resolve: point to element','4  Click'].map(x=>`<div class=chip>${x}</div>`).join('')}</div>
   <div class=task>Task: ${cfg.task}</div><div class=note hidden></div><div class=cap></div>`;
  document.body.parentElement.appendChild(ov);
  window.__ov = ov;
}"""

FRAME_JS = r"""(f) => {
  const ov = window.__ov, q = s => ov.querySelector(s);
  ov.querySelectorAll('.chip').forEach((c, i) => { c.className = 'chip' + (i + 1 === f.stage ? ' on' : i + 1 < f.stage ? ' done' : ''); });
  q('.cap').textContent = f.cap;
  const note = q('.note'); note.hidden = !f.note; note.textContent = f.note || '';
  ov.querySelectorAll('.xh,.box,.ring,.toast').forEach(e => e.remove());
  if (f.xh) { const d = document.createElement('div'); d.className = 'xh'; d.style.left = f.xh.x + 'px'; d.style.top = f.xh.y + 'px';
    d.innerHTML = '<i class=h></i><i class=v></i><b></b>' + (f.xh.label ? `<u>${f.xh.label}</u>` : ''); ov.appendChild(d); }
  if (f.box) { const d = document.createElement('div'); d.className = 'box';
    Object.assign(d.style, {left: f.box.x - 6 + 'px', top: f.box.y - 6 + 'px', width: f.box.w + 12 + 'px', height: f.box.h + 12 + 'px'});
    d.innerHTML = `<u>${f.box.label}</u>`; ov.appendChild(d); }
  if (f.ring) { const d = document.createElement('div'); d.className = 'ring';
    Object.assign(d.style, {left: f.ring.x + 'px', top: f.ring.y + 'px', width: f.ring.r * 2 + 'px', height: f.ring.r * 2 + 'px', opacity: f.ring.o}); ov.appendChild(d); }
  if (f.toast) { const d = document.createElement('div'); d.className = 'toast'; d.textContent = f.toast; ov.appendChild(d); }
}"""


def serve(d):
    class Q(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a, **k): pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=str(d)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}/"


def ease(u): u = max(0.0, min(1.0, u)); return u * u * (3 - 2 * u)


async def main():
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp()); shutil.copy(PAGE, tmp / "page.html")
    base = serve(tmp)
    async with async_playwright() as p:
        br = await p.chromium.launch(args=["--no-sandbox"])
        ctx = await br.new_context(viewport={"width": W, "height": H}, device_scale_factor=1)
        await ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
        page = await ctx.new_page()
        await page.goto(base + "page.html"); await page.wait_for_timeout(200)
        await page.evaluate(OVERLAY_JS, {"zoom": ZOOM, "task": TASK})
        await page.wait_for_timeout(100)

        # 1. the REAL DOM read, looking for the thing by name
        found = {}
        for word in ("delete", "trash"):
            r = await page.evaluate(SNAPSHOT_JS, {"attr": "data-gif", "start": 1, "maxEls": 60, "textChars": 0, "textOffset": 0, "find": word})
            found[word] = len(r["elements"])
        allr = await page.evaluate(SNAPSHOT_JS, {"attr": "data-gif", "start": 1, "maxEls": 60, "textChars": 0, "textOffset": 0, "find": ""})
        named = [e for e in allr["elements"] if e.get("name")]
        dom_note = f"snapshot find='delete' -> {found['delete']} match\nsnapshot find='trash'  -> {found['trash']} match\nelements with a name: {len(named)} of {len(allr['elements'])}"

        # the RECORDED model answer: centre of the target, on the 0..1000 scale of the picture
        bb = await page.evaluate("(()=>{const r=document.getElementById('trash').getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height}})()")
        # zoom: getBoundingClientRect is in the zoomed (viewport) space in current Chromium; check against hit test below
        cx, cy = bb["x"] + bb["w"] / 2, bb["y"] + bb["h"] / 2
        px, py = round(cx / W * 1000), round(cy / H * 1000)
        view = {"vw": W, "vh": H, "dpr": 1, "sx": 0, "sy": 0}
        tx, ty = to_client(px, py, "rel1000", view)            # REAL conversion code path
        hit = await page.evaluate("([x,y])=>{const e=document.elementFromPoint(x,y);const t=e&&e.closest('.ic');const r=(t||e).getBoundingClientRect();return {id:t?t.id:(e?e.tagName:''),x:r.x,y:r.y,w:r.width,h:r.height}}", [tx, ty])
        assert hit["id"] == "trash", hit
        meta = {"dom": found, "named": len(named), "of": len(allr["elements"]), "point_rel1000": [px, py], "client_px": [tx, ty], "resolved": hit["id"]}

        n = int(10 * fps); clicked = False
        sx0, sy0 = W * 0.5, H * 0.72          # where the crosshair starts (the middle of the picture)
        for i in range(n):
            t = i / fps
            f = {"stage": 1, "cap": "DOM first: it finds nothing, the icons have no names", "note": None}
            if t < 2.4:
                f["note"] = dom_note if t > 0.8 else None
            elif t < 4.6:
                u = ease((t - 2.4) / 1.6)
                f.update(stage=2, cap="Look: the vision model answers a point on a 0..1000 grid",
                         xh={"x": sx0 + (tx - sx0) * u, "y": sy0 + (ty - sy0) * u,
                             "label": f"({px}, {py})" if u > 0.95 else None},
                         note=f"model point (recorded): x={px}  y={py}\nconvention rel1000, viewport {W}x{H}")
            elif t < 6.2:
                f.update(stage=3, cap="Resolve: to_client() turns it into CSS pixels, then a hit test",
                         xh={"x": tx, "y": ty, "label": None},
                         note=f"to_client -> ({tx:.1f}, {ty:.1f}) px\nelementFromPoint -> #{hit['id']}")
                if t > 5.0:
                    f["box"] = {"x": hit["x"], "y": hit["y"], "w": hit["w"], "h": hit["h"], "label": "#trash resolved"}
            else:
                f.update(stage=4, cap="Click: the real click lands, the page's own handler answers",
                         box={"x": hit["x"], "y": hit["y"], "w": hit["w"], "h": hit["h"], "label": "#trash"})
                if t >= 6.6 and not clicked:
                    await page.mouse.click(tx, ty); clicked = True
                if t < 7.4: f["ring"] = {"x": tx, "y": ty, "r": 8 + (t - 6.2) * 40, "o": max(0, 1 - (t - 6.2) / 1.2)}
                if clicked:
                    res = await page.evaluate("window.__result")
                    f["toast"] = f"page handler fired: __result = '{res}'"
                    meta["page_result"] = res
            await page.evaluate(FRAME_JS, f)
            await page.screenshot(path=str(out / f"f{i:04d}.png"))
        (out / "meta.json").write_text(json.dumps(meta, indent=1))
        await br.close()
    print(meta)

asyncio.run(main())
