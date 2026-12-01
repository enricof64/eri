# SPDX-License-Identifier: AGPL-3.0-only
"""Minimal OpenAI-compatible streaming server for recording Pi RPC fixtures."""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

PROMPT_TOKENS = int(sys.argv[2]) if len(sys.argv) > 2 else 15000
calls = {"n": 0}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        calls["n"] += 1
        sys.stderr.write("REQ %d stream=%s msgs=%d\n" % (calls["n"], body.get("stream"), len(body.get("messages", []))))
        text = "Summary: the user asked for a greeting." if any("summar" in json.dumps(m).lower()[:4000] for m in body.get("messages", [])[-1:]) else "Hello from the fake model."
        pt = PROMPT_TOKENS + 1000 * calls["n"]
        if "big" in json.dumps(body.get("messages", [])[-1:]):
            pt = 20000
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        def chunk(d):
            self.wfile.write(("data: " + json.dumps(d) + "\n\n").encode())
        base = {"id": "c%d" % calls["n"], "object": "chat.completion.chunk", "model": body.get("model")}
        chunk({**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}}]})
        chunk({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        chunk({**base, "choices": [], "usage": {"prompt_tokens": pt, "completion_tokens": 120,
               "total_tokens": pt + 120, "prompt_tokens_details": {"cached_tokens": 2000}}})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
