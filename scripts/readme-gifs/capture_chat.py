# SPDX-License-Identifier: MPL-2.0
"""Frames of the ERI Chat demo. Runs INSIDE the browser-agent image, no network.

Serves eri-brain-dashboard/ from localhost and opens the REAL chat page (chat.html). Every /assist/ and /api/ call is
stubbed with SYNTHETIC data (a person called Alex, "Sample Project"), and the WebSocket to the assistant is replaced by a
scripted one that streams the same messages the server would (steps, text deltas, done). Playwright's fake clock steps
the page, so the capture is repeatable. The caption strip at the top is added by this script, it is not part of the product.
Usage: capture_chat.py REPO_DIR OUT_DIR [FPS]
"""
import asyncio, functools, http.server, json, sys, threading
from pathlib import Path
from playwright.async_api import async_playwright

repo, out = Path(sys.argv[1]), Path(sys.argv[2])
fps = float(sys.argv[3]) if len(sys.argv) > 3 else 8
W, H = 960, 600           # captured at this size, scaled to 720 px by assemble.py
T0 = 1767268800000        # fake "now": 2026-01-01 12:00 UTC, so every timestamp is synthetic
DUR = 12500

QUESTION = "Can you plan a relaxed weekend in Lisbon for Sam and me?"
ANSWER = ("Here is a relaxed plan, based on what I remember about you two [1]:\n\n"
          "- **Saturday:** slow breakfast, then the Gulbenkian Museum and a walk through Alfama.\n"
          "- **Sunday:** a tram ride to Belem, lunch by the river, home by 6 pm.\n\n"
          "It looks dry and 19 degrees both days, so no umbrella is needed.")

CAPTIONS = [  # (from ms, text): what to notice at that moment
    (0, "ERI Chat: ask in plain language"),
    (3600, "It searches your memory and checks the weather"),
    (6200, "The answer cites the memory it used"),
    (7900, "Each tool call is listed, nothing hidden"),
    (9100, "Conversations are grouped in projects"),
]

PROJECTS = [
    {"id": "p1", "name": "Sample Project", "description": "A fictional project used for this demo", "color": "#6d8cff",
     "conversation_count": 4, "pinned": True, "instructions": "", "archived": False},
    {"id": "p2", "name": "Home Garden", "description": "Planting notes and a watering schedule", "color": "#3fb68b",
     "conversation_count": 2, "pinned": False, "instructions": "", "archived": False},
    {"id": "p3", "name": "Reading List", "description": "Books to read and short summaries", "color": "#e0a458",
     "conversation_count": 7, "pinned": False, "instructions": "", "archived": False},
]
CONV_BASE = {"category": "chat", "pinned": False, "read_only": False, "shared": False, "title_source": "auto", "archived": False}
OLD = [
    {**CONV_BASE, "id": "c-old1", "title": "Summary of the meeting notes", "updated_at": T0 / 1000 - 3600 * 5, "project_id": "p1"},
    {**CONV_BASE, "id": "c-old2", "title": "Birthday gift ideas for Sam", "updated_at": T0 / 1000 - 3600 * 27},
    {**CONV_BASE, "id": "c-old3", "title": "Garden watering schedule", "updated_at": T0 / 1000 - 3600 * 50, "project_id": "p2"},
]
TRIP = {**CONV_BASE, "id": "c-trip", "title": "Weekend in Lisbon", "updated_at": T0 / 1000, "created_at": T0 / 1000, "project_id": None}
MESSAGES = [
    {"id": "m1", "seq": 1, "role": "user", "content": QUESTION, "created_at": T0 / 1000 - 8},
    {"id": "m2", "seq": 2, "role": "assistant", "content": ANSWER, "created_at": T0 / 1000,
     "timings": {"total": 5200},
     "steps": [
         {"id": "s1", "kind": "tool", "name": "search_memories", "args": "weekend trips, Sam", "status": "ok", "results": 3, "ms": 820},
         {"id": "s2", "kind": "tool", "name": "get_weather", "args": "Lisbon, Saturday and Sunday", "status": "ok", "ms": 640}],
     "sources": [{"n": 1, "kind": "brain", "doc_id": "mem-demo-1", "source": "Memory",
                  "title": "Alex and Sam like museums and slow mornings", "user_id": "alex"}]},
]

# Replaces WebSocket: answers `hello` with `ready` and streams one scripted turn on the page's (fake) clock.
FAKE_WS = r"""(() => {
  const ANSWER = %s;
  class FakeWS {
    constructor(url) { this.url = url; this.readyState = 0; setTimeout(() => { this.readyState = 1; this.onopen && this.onopen({}); }, 20); }
    send(raw) {
      const m = JSON.parse(raw);
      if (m.type === 'hello') return this._emit({ type: 'ready', session_id: 'demo' });
      if (m.type !== 'text') return;
      const id = m.turn_id, at = (ms, o) => setTimeout(() => this._emit({ turn_id: id, ...o }), ms);
      at(200, { type: 'turn_started', conversation_id: 'c-trip' });
      at(400, { type: 'step', step: { id: 's1', kind: 'tool', name: 'search_memories', args: 'weekend trips, Sam', status: 'running' } });
      at(1300, { type: 'step', step: { id: 's1', kind: 'tool', name: 'search_memories', args: 'weekend trips, Sam', status: 'ok', results: 3, ms: 820 } });
      at(1500, { type: 'step', step: { id: 's2', kind: 'tool', name: 'get_weather', args: 'Lisbon, Saturday and Sunday', status: 'running' } });
      at(2200, { type: 'step', step: { id: 's2', kind: 'tool', name: 'get_weather', args: 'Lisbon, Saturday and Sunday', status: 'ok', ms: 640 } });
      const words = ANSWER.split(/(?<=\s)/); let t = 2500;
      for (let i = 0; i < words.length; i += 2) { const d = words.slice(i, i + 2).join(''); at(t, { type: 'text_delta', delta: d }); t += 110; }
      at(t + 100, { type: 'text_done', text: ANSWER });
      at(t + 200, { type: 'done', conversation_id: 'c-trip', message_id: 'm2', timings: { total: 5200 } });
      setTimeout(() => console.log('FAKEWS_DONE'), t + 190);
    }
    _emit(o) { this.onmessage && this.onmessage({ data: JSON.stringify(o) }); }
    close() { this.readyState = 3; this.onclose && this.onclose({ code: 1000 }); }
  }
  window.WebSocket = FakeWS;
})();""" % json.dumps(ANSWER)

CAP_JS = """(t) => { let c = document.getElementById('gif-cap');
  if (!c) { c = document.createElement('div'); c.id = 'gif-cap';
    c.style.cssText = 'position:fixed;left:0;top:0;height:40px;right:180px;z-index:99999;display:flex;align-items:center;padding:0 18px;font:600 15px system-ui,sans-serif;color:#cfd6ff;background:#0C0D0F;letter-spacing:.2px;pointer-events:none';
    document.body.appendChild(c); }
  if (c.textContent !== t) c.textContent = t; }"""


def serve():
    class Q(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a, **k): pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=str(repo / "eri-brain-dashboard")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}"


async def main():
    out.mkdir(parents=True, exist_ok=True)
    base = serve()
    st = {"done": False}
    async with async_playwright() as p:
        br = await p.chromium.launch(args=["--no-sandbox"])
        ctx = await br.new_context(viewport={"width": W, "height": H}, device_scale_factor=1, color_scheme="dark",
                                   timezone_id="UTC", locale="en-US")
        await ctx.add_init_script("try{localStorage.setItem('sb-theme','dark');localStorage.setItem('sb-lang','en')}catch(e){}")
        await ctx.add_init_script(FAKE_WS)

        async def stub(route):
            u = route.request.url
            if u.startswith(base + "/assist/") or u.startswith(base + "/api/"):
                path = u[len(base):].split("?")[0]; meth = route.request.method
                body = {}
                if path == "/assist/v1/me":
                    body = {"user_id": "alex", "display_name": "Alex", "assistant_name": "ERI"}
                elif path == "/assist/v1/history/projects":
                    body = {"results": PROJECTS}
                elif path == "/assist/v1/history/conversations" and meth == "POST":
                    body = {**TRIP, "title": ""}
                elif path == "/assist/v1/history/conversations":
                    body = {"results": ([TRIP] if st["done"] else []) + OLD, "next_before": None}
                elif path == "/assist/v1/history/conversations/c-trip":
                    body = {"conversation": TRIP, "messages": MESSAGES, "has_more": False}
                elif path == "/assist/v1/history/categories":
                    body = {"counts": {}}
                elif path in ("/assist/v1/agents",):
                    body = {"results": []}
                return await route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
            if not u.startswith(base):
                return await route.abort()           # belt and braces: nothing leaves localhost
            return await route.continue_()
        await ctx.route("**/*", stub)
        page = await ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.on("console", lambda m: st.__setitem__("done", True) if m.text == "FAKEWS_DONE" else None)
        await page.clock.install(time=T0)
        await page.clock.pause_at(T0 + 1000)
        await page.goto(base + "/chat.html")
        await page.clock.run_for(2500)
        await page.wait_for_selector(".chat-input", timeout=8000)

        n = int(DUR / 1000 * fps); step = 1000 / fps; t = 0.0
        typed = 0; sent = folded = menu = opened = False
        for i in range(n):
            if 1000 <= t and typed < len(QUESTION):            # about 30 characters per second
                upto = min(len(QUESTION), int((t - 1000) / 1000 * 30) + 1)
                if upto > typed:
                    if typed == 0: await page.click(".chat-input")
                    await page.keyboard.type(QUESTION[typed:upto]); typed = upto
            if typed >= len(QUESTION) and not sent and t >= 3000:
                await page.keyboard.press("Enter"); sent = True
            if st["done"] and not folded and t >= 7900:
                await page.click(".chat-steps-fold summary"); folded = True
            if folded and not menu and t >= 9100:
                await page.click(".chat-menu"); menu = True
            if menu and not opened and t >= 10300:
                await page.click('[data-nav="projects"]'); opened = True
            cap = [c for ms, c in CAPTIONS if ms <= t][-1]
            await page.evaluate(CAP_JS, cap)
            await page.screenshot(path=str(out / f"f{i:04d}.png"))
            await page.clock.run_for(int(round(step))); t += step
        (out / "errors.txt").write_text("\n".join(errs))
        print("frames", n, "errors", len(errs), "sent", sent, "done", st["done"], "folded", folded, "projects", opened)
        await br.close()

asyncio.run(main())
