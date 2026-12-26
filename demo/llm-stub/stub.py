# SPDX-License-Identifier: MPL-2.0
"""The model of the demo server: an OpenAI-compatible stub with canned answers. Never reaches the Internet.

/v1/models, /v1/chat/completions (a fixed, honest answer; Server-Sent Events when `stream` is true, as the apps ask) and
/v1/embeddings (1024 deterministic dimensions per text, so a document is found again by its own words).
The key is read from DEMO_LLM_KEY (no default: the stub refuses to start without one). Standard library only.

It does not understand anything: a reviewer who asks the assistant a question gets the canned reply below, which says
so. That is the point: no model cost, no data leaving the host, nothing to abuse. Search, documents, tasks, notes,
mail and finance do not need a model and work as in a real install.
"""
import hashlib
import json
import math
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = os.environ.get("DEMO_LLM_KEY", "")
CHAT = os.environ.get("DEMO_LLM_CHAT_MODEL", "demo-chat")
EMBED = os.environ.get("DEMO_LLM_EMBED_MODEL", "demo-embed")
DIMS = 1024
MAX_BODY = 1_000_000
ANSWER = ("This is the ERI demo server. Its language model is a stub that gives a fixed reply, so the assistant cannot "
          "reason about your question here. Everything else works on the invented data: search the documents and "
          "memories, open the tasks, notes, calendar, mail and files, and look at the finance screens.")


def vec(text):
    out, i = [], 0
    while len(out) < DIMS:
        out += [b / 255 - 0.5 for b in hashlib.sha256(f"{i}:{text}".encode()).digest()]
        i += 1
    v = out[:DIMS]
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):       # no request lines: they would carry prompts
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _auth(self):
        return bool(KEY) and self.headers.get("Authorization") == "Bearer " + KEY

    def do_GET(self):
        if self.path == "/health":
            return self._json(200, {"status": "ok"})
        if not self._auth():
            return self._json(401, {"error": {"message": "bad key"}})
        self._json(200, {"object": "list", "data": [{"id": CHAT, "object": "model"}, {"id": EMBED, "object": "model"}]})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            return self._json(413, {"error": {"message": "too large"}})
        body = self.rfile.read(n)
        if not self._auth():
            return self._json(401, {"error": {"message": "bad key"}})
        try:
            req = json.loads(body or b"{}")
        except ValueError:
            return self._json(400, {"error": {"message": "bad json"}})
        if self.path.endswith("/embeddings"):
            inp = req.get("input")
            inp = [inp] if isinstance(inp, str) else (inp or [])
            return self._json(200, {"object": "list", "model": req.get("model") or EMBED, "usage": {"prompt_tokens": 1, "total_tokens": 1},
                                    "data": [{"object": "embedding", "index": i, "embedding": vec(str(t))} for i, t in enumerate(inp)]})
        model = req.get("model") or CHAT
        if req.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            words = ANSWER.split(" ")
            frames = [{"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]}]
            frames += [{"choices": [{"index": 0, "delta": {"content": w + " "}}]} for w in words]
            frames += [{"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]
            for f in frames:
                f.update({"id": "demo", "object": "chat.completion.chunk", "model": model, "created": int(time.time())})
                data = ("data: " + json.dumps(f) + "\n\n").encode()
                self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
            end = b"data: [DONE]\n\n"
            self.wfile.write(f"{len(end):x}\r\n".encode() + end + b"\r\n0\r\n\r\n")
            return
        self._json(200, {"id": "demo", "object": "chat.completion", "model": model, "created": int(time.time()),
                         "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": ANSWER}}],
                         "usage": {"prompt_tokens": 1, "completion_tokens": len(ANSWER.split()), "total_tokens": 1 + len(ANSWER.split())}})


def serve(host="0.0.0.0", port=8000):
    return ThreadingHTTPServer((host, port), H)


def main():
    if len(KEY) < 16:
        sys.exit("demo-llm: set DEMO_LLM_KEY (16 characters or more)")
    serve().serve_forever()


if __name__ == "__main__":
    main()
