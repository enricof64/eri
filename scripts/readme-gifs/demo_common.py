# SPDX-License-Identifier: MPL-2.0
"""Shared helpers of the chat demo captures (capture_chat_agents.py, capture_code_tasks.py). Runs INSIDE the browser-agent
image, no network. The real web client is served from localhost; /assist/ and /api/ are stubbed with SYNTHETIC data, the
assistant WebSocket is a scripted one, Playwright's fake clock steps the page. The caption strip is added by the script."""
import functools, http.server, json, threading
from pathlib import Path

W, H = 960, 600
T0 = 1767268800000        # fake "now": 2026-01-01 12:00 UTC, so every timestamp is synthetic
BASE_CONV = {"category": "chat", "pinned": False, "read_only": False, "shared": False, "title_source": "auto", "archived": False}

# Replaces WebSocket: `hello` -> `ready`; a `text` message plays SCRIPT = [{at, ev}] on the page's (fake) clock.
# In an ev, the string "$NOW" is replaced by the fake Date.now() at send time.
FAKE_WS = r"""(() => {
  const SCRIPT = %s;
  class FakeWS {
    constructor(url) { this.url = url; this.readyState = 0; setTimeout(() => { this.readyState = 1; this.onopen && this.onopen({}); }, 20); }
    send(raw) {
      const m = JSON.parse(raw);
      if (m.type === 'hello') return this._emit({ type: 'ready', session_id: 'demo' });
      if (m.type !== 'text') return;
      const id = m.turn_id, now = Date.now(), n = SCRIPT.length;
      const fix = v => JSON.parse(JSON.stringify(v, (k, x) => x === '$NOW' ? now : x));
      SCRIPT.forEach((s, i) => setTimeout(() => {
        this._emit({ turn_id: id, ...fix(s.ev) });
        if (i === n - 1) console.log('FAKEWS_DONE');
      }, s.at));
    }
    _emit(o) { this.onmessage && this.onmessage({ data: JSON.stringify(o) }); }
    close() { this.readyState = 3; this.onclose && this.onclose({ code: 1000 }); }
  }
  window.WebSocket = FakeWS;
})();"""


def fake_ws(script):
    return FAKE_WS % json.dumps(script)


def deltas(text, start, step=110, per=2):
    """Text split into `per`-word deltas -> script items, plus the time after the last one."""
    import re
    words = re.split(r"(?<=\s)", text)
    out, t = [], start
    for i in range(0, len(words), per):
        out.append({"at": t, "ev": {"type": "text_delta", "delta": "".join(words[i:i + per])}}); t += step
    return out, t


CAP_JS = """(t) => { let c = document.getElementById('gif-cap');
  if (!c) { c = document.createElement('div'); c.id = 'gif-cap';
    c.style.cssText = 'position:fixed;left:0;top:0;height:40px;right:180px;z-index:99999;display:flex;align-items:center;padding:0 18px;font:600 15px system-ui,sans-serif;color:#cfd6ff;background:#0C0D0F;letter-spacing:.2px;pointer-events:none';
    document.body.appendChild(c); }
  if (c.textContent !== t) c.textContent = t; }"""


def serve(repo):
    class Q(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a, **k): pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=str(Path(repo) / "eri-brain-dashboard")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}"


async def open_context(p, base, script, handler):
    """A dark, English, UTC, 960x600 context whose /assist/ and /api/ calls go to `handler(path, method, body) -> dict`."""
    br = await p.chromium.launch(args=["--no-sandbox"])
    ctx = await br.new_context(viewport={"width": W, "height": H}, device_scale_factor=1, color_scheme="dark",
                               timezone_id="UTC", locale="en-US")
    await ctx.add_init_script("try{localStorage.setItem('sb-theme','dark');localStorage.setItem('sb-lang','en')}catch(e){}")
    await ctx.add_init_script(fake_ws(script))

    async def stub(route):
        u = route.request.url
        if u.startswith(base + "/assist/") or u.startswith(base + "/api/"):
            path = u[len(base):].split("?")[0]
            try:
                body = json.loads(route.request.post_data or "{}")
            except Exception:
                body = {}
            res = handler(path, route.request.method, body, u)
            if isinstance(res, str):                      # a server-sent-events body (the Code session's live stream)
                return await route.fulfill(status=200, content_type="text/event-stream", body=res)
            return await route.fulfill(status=200, content_type="application/json", body=json.dumps(res if res is not None else {}))
        if not u.startswith(base):
            return await route.abort()           # belt and braces: nothing leaves localhost
        return await route.continue_()
    await ctx.route("**/*", stub)
    return br, ctx
