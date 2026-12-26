#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""A fixed-latency OpenAI-compatible stub, so the shadow stack measures ERI's own code, not a model.

/v1/embeddings      -> deterministic 1024-dim unit vectors (hash of the text), after STUB_EMBED_MS
/v1/chat/completions -> a short fixed answer, streamed (SSE) or not, after STUB_CHAT_MS
/v1/rerank, /rerank -> scores by position
/v1/models, /health -> lists one model
Stdlib only. Threads, so concurrent callers do not queue behind each other.
"""
import hashlib, json, math, os, struct, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EMBED_MS = float(os.environ.get("STUB_EMBED_MS", "0"))
CHAT_MS = float(os.environ.get("STUB_CHAT_MS", "0"))
DIM = int(os.environ.get("STUB_DIM", "1024"))
ANSWER = "Ok."


def vec(text):
    out, i = [], 0
    while len(out) < DIM:
        h = hashlib.sha256(f"{i}:{text}".encode()).digest(); i += 1
        out.extend(x / 2**31 for x in struct.unpack("<8i", h))
    out = out[:DIM]; n = math.sqrt(sum(x * x for x in out)) or 1.0
    return [x / n for x in out]


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True   # A/B variant: no Nagle + delayed-ACK 40 ms artefact on multi-write responses

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._json({"object": "list", "data": [{"id": m, "object": "model"} for m in ("stub", "stub-embed")]})
        return self._json({"status": "ok"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        p = self.path
        if p.endswith("/embeddings"):
            time.sleep(EMBED_MS / 1000)
            inp = body.get("input"); inp = [inp] if isinstance(inp, str) else inp
            return self._json({"object": "list", "model": body.get("model"), "usage": {"prompt_tokens": 1, "total_tokens": 1},
                               "data": [{"object": "embedding", "index": i, "embedding": vec(t)} for i, t in enumerate(inp)]})
        if p.endswith("/rerank"):
            docs = body.get("documents") or []
            return self._json({"results": [{"index": i, "relevance_score": 1.0 / (i + 1)} for i in range(len(docs))]})
        if p.endswith("/chat/completions"):
            time.sleep(CHAT_MS / 1000)
            usage = {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
            if body.get("stream"):
                self.send_response(200); self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache"); self.send_header("Connection", "close"); self.end_headers()
                for ch in ({"role": "assistant", "content": ""}, {"content": ANSWER}):
                    d = {"id": "stub", "object": "chat.completion.chunk", "model": body.get("model"),
                         "choices": [{"index": 0, "delta": ch, "finish_reason": None}]}
                    self.wfile.write(f"data: {json.dumps(d)}\n\n".encode())
                d = {"id": "stub", "object": "chat.completion.chunk", "model": body.get("model"),
                     "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage}
                self.wfile.write(f"data: {json.dumps(d)}\n\ndata: [DONE]\n\n".encode()); self.wfile.flush()
                self.close_connection = True
                return
            return self._json({"id": "stub", "object": "chat.completion", "model": body.get("model"), "usage": usage,
                               "choices": [{"index": 0, "finish_reason": "stop",
                                            "message": {"role": "assistant", "content": ANSWER}}]})
        return self._json({"error": "not found"}, 404)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("STUB_PORT", "4000"))), H).serve_forever()
