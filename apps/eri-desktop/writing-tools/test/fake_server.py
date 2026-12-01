#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""A fake ERI server + fake local llama.cpp for test-eri-text.sh. Records requests in a JSON-lines file."""
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

mode, port, log = sys.argv[1], int(sys.argv[2]), sys.argv[3]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        self._send(200, {"data": []})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); body = json.loads(self.rfile.read(n))
        with open(log, "a") as f:
            f.write(json.dumps({"path": self.path, "auth": self.headers.get("Authorization"), "body": body}) + "\n")
        if mode == "eri":
            if self.headers.get("Authorization") != "Bearer sbmcp_test":
                return self._send(401, {"error": {"code": "auth.missing", "message": "x"}})
            if body.get("text", "").startswith("TOOLONG"):
                return self._send(413, {"error": {"code": "text.too_long", "message": "the text is longer than 20000 characters"}})
            if body.get("text", "").startswith("DOWN"):
                return self._send(503, {"error": {"code": "x", "message": "down"}})
            return self._send(200, {"text": "<" + body["action"] + ">" + body["text"], "model": "m", "tokens": 1})
        # local llama.cpp
        return self._send(200, {"choices": [{"message": {"content": "LOCAL:" + body["messages"][1]["content"]}}]})


HTTPServer(("127.0.0.1", port), H).serve_forever()
