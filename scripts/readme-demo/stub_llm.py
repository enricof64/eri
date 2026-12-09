# SPDX-License-Identifier: AGPL-3.0-only
"""Scripted stand-in for an OpenAI-compatible model, used ONLY to record the README demo (scripts/readme-demo/record.sh).

It answers the three things the demo needs, with fixed text, so the recording is repeatable and needs no GPU or API key:
  * /v1/embeddings: 1024 dimensions, a bag-of-words hash (a memory is found again by the words it shares with the question);
  * the interview extraction (system prompt "You turn ONE answer ... into candidate facts"): a canned JSON per question;
  * mem0's memory extraction: a canned list of memories per conversation;
  * the chat: a short canned reply (or one scripted tool call, whose real result can decide the final reply)
    chosen by keywords in the last user message, streamed as server-sent events.
Anything it does not know gets a short generic reply and a line on stdout. Requires `Authorization: Bearer demo-key`.
"""
import hashlib, json, math, re, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = "demo-key"
SCRIPT = json.load(open(sys.argv[1])) if len(sys.argv) > 1 else {"interview": [], "chat": [], "default": "Sure."}


STOP = {"the", "a", "an", "to", "or", "of", "and", "do", "i", "you", "what", "is", "in", "my", "me", "that", "it", "for", "on"}


def vec(text):
    """A bag-of-words hash: texts that share words (by their first five letters) are close, unrelated ones are not.
    Enough for «I prefer green tea» to be found again by «what do I prefer to drink, tea or coffee»."""
    v = [0.0] * 1024
    for w in re.findall(r"[a-z0-9']+", text.lower()):
        if w in STOP:
            continue
        h = hashlib.sha256(w[:5].encode()).digest()
        v[int.from_bytes(h[:4], "big") % 1024] += 1.0 if h[4] & 1 else -1.0
    h = hashlib.sha256(text.encode()).digest()
    for i in range(0, 32, 2):                           # a little per-text noise: two different texts never tie
        v[int.from_bytes(h[i:i + 2], "big") % 1024] += 0.05
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def text_of(m):
    c = m.get("content")
    return c if isinstance(c, str) else " ".join(p.get("text", "") for p in (c or []) if isinstance(p, dict))


def pick(req):
    msgs = req.get("messages") or []
    sysm = " ".join(text_of(m) for m in msgs if m.get("role") == "system")
    last = next((text_of(m) for m in reversed(msgs) if m.get("role") == "user"), "")
    if "candidate facts" in sysm:                       # the interview's extraction call
        q = re.search(r"Question asked \(fixed text\): (.*)", last)
        qt = (q.group(1) if q else "").lower()
        for it in SCRIPT["interview"]:
            if it["match"].lower() in qt:
                return json.dumps(it["json"])
        return json.dumps({"slots": []})
    if "Memory Extractor" in sysm:                      # mem0's extraction of what a conversation said
        for it in SCRIPT.get("memory", []):
            if re.search(it["match"], last, re.I):
                return json.dumps({"memory": [{"id": str(i), "text": t} for i, t in enumerate(it["memory"])]})
        return json.dumps({"memory": []})
    after_tool = bool(msgs) and msgs[-1].get("role") == "tool"
    for it in SCRIPT["chat"]:
        if re.search(it["match"], last, re.I):
            if not after_tool:
                return it.get("tool") or it["reply"]
            cond = it.get("reply_if")                   # the answer depends on what the tool really returned
            if cond:
                return cond["reply"] if cond["contains"].lower() in text_of(msgs[-1]).lower() else cond["else"]
            return it["reply"]
    print("UNMATCHED", repr(last[:160]), "| system:", repr(sysm[:120]), "| tools:", len(req.get("tools") or []), "| after_tool:", after_tool, flush=True)
    return SCRIPT["default"]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        self._json(200, {"object": "list", "data": [{"id": "demo-chat"}, {"id": "demo-embed"}]})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); req = json.loads(self.rfile.read(n) or b"{}")
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            return self._json(401, {"error": {"message": "bad key"}})
        if self.path.endswith("/embeddings"):
            inp = req.get("input"); inp = [inp] if isinstance(inp, str) else inp
            return self._json(200, {"object": "list", "model": req.get("model"),
                                    "data": [{"index": i, "embedding": vec(t)} for i, t in enumerate(inp)]})
        out = pick(req)
        tool = None
        if isinstance(out, dict):                      # a scripted tool call: {"name": ..., "arguments": {...}}
            names = [t["function"]["name"] for t in req.get("tools") or []]
            tool = out if out["name"] in names else None
            out = "Done." if tool is None else ""
        usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        msg = {"role": "assistant", "content": out}
        if tool:
            msg["tool_calls"] = [{"id": "call_demo", "type": "function",
                                  "function": {"name": tool["name"], "arguments": json.dumps(tool["arguments"])}}]
        if not req.get("stream"):
            return self._json(200, {"id": "demo", "object": "chat.completion", "model": req.get("model"), "usage": usage,
                                    "choices": [{"index": 0, "finish_reason": "tool_calls" if tool else "stop", "message": msg}]})
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()

        def ev(delta, fin=None):
            self.wfile.write(("data: " + json.dumps({"id": "demo", "object": "chat.completion.chunk", "model": req.get("model"),
                                                     "choices": [{"index": 0, "delta": delta, "finish_reason": fin}]}) + "\n\n").encode()); self.wfile.flush()
        ev({"role": "assistant", "content": ""})
        if tool:
            ev({"tool_calls": [{"index": 0, "id": "call_demo", "type": "function",
                                "function": {"name": tool["name"], "arguments": json.dumps(tool["arguments"])}}]})
        else:
            for w in re.findall(r"\S+\s*", out):
                ev({"content": w}); time.sleep(0.03)
        ev({}, "tool_calls" if tool else "stop")
        self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush()


ThreadingHTTPServer(("0.0.0.0", 8000), H).serve_forever()
