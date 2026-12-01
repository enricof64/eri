# SPDX-License-Identifier: AGPL-3.0-only
"""Fake OpenAI-compatible endpoint for install-smoke.yml (#377). Test only.

/v1/models, /v1/chat/completions (always "ok") and /v1/embeddings (1024
deterministic dimensions per text, so a memory is found again by its own
text). Requires `Authorization: Bearer test-key-123`, so the installer's
handling of the key is tested too.
"""
import hashlib, json, math
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
def vec(text):
    out=[]; i=0
    while len(out)<1024:
        h=hashlib.sha256(f"{i}:{text}".encode()).digest(); i+=1
        out += [b/255-0.5 for b in h]
    v=out[:1024]; n=math.sqrt(sum(x*x for x in v)); return [x/n for x in v]
class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        b=json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        self._send(200, {"object":"list","data":[{"id":"fake-chat"},{"id":"fake-embed"}]})
    def do_POST(self):
        n=int(self.headers.get("Content-Length") or 0); req=json.loads(self.rfile.read(n) or b"{}")
        if self.headers.get("Authorization") != "Bearer test-key-123":
            return self._send(401, {"error":{"message":"bad key"}})
        if self.path.endswith("/embeddings"):
            inp=req.get("input"); inp=[inp] if isinstance(inp,str) else inp
            return self._send(200, {"object":"list","data":[{"index":i,"embedding":vec(t)} for i,t in enumerate(inp)],"model":req.get("model")})
        return self._send(200, {"id":"x","object":"chat.completion","model":req.get("model"),
            "choices":[{"index":0,"finish_reason":"stop","message":{"role":"assistant","content":"ok"}}],
            "usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}})
ThreadingHTTPServer(("0.0.0.0",8000),H).serve_forever()
